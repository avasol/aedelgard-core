"""Live model discovery: which models THIS running body can actually use.

The picker used to know only what Aedelsten's public catalogue says. This
module asks the doors the body already holds, with zero prompting: every probe
is a list/metadata call, never an inference call.

  * keyed providers (the ring's keys): GET <base>/models
  * AWS: Bedrock ListFoundationModels + ListInferenceProfiles +
    GetFoundationModelAvailability, through the host's credential chain
  * Azure: managed identity -> ARM, every Cognitive Services account's
    deployments the identity can see
  * GCP: ambient credentials -> Vertex Model Garden (publishers/google)

Aedelsten stays the source of metadata (prices, tiers, features); discovery
decides what is usable, and its own windows win where the provider states one.

Concurrency: ``snapshot()`` never blocks and never touches the network.
``refresh_async()`` starts at most one daemon worker; no lock is held across a
network call (the request path only ever does ``acquire(blocking=False)``).
Every probe fails quietly: no credentials -> status "absent", nothing logged
above debug. The cache on disk holds model lists only, never a credential.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from pathlib import Path

log = logging.getLogger("aedelgard.model_discovery")

TTL_S = 15 * 60
CACHE_NAME = "model-discovery.json"
_HTTP_TIMEOUT = 8.0
_META_TIMEOUT = 1.0          # cloud metadata endpoints answer in ms on-cloud

# Ids that are not conversational brains (embeddings, speech, images, ...).
_NOT_CHAT = re.compile(
    r"embed|tts|whisper|transcribe|audio|realtime|moderation|dall-e|sora|veo|"
    r"imagen|image|rerank|aqa|search|computer-use|guard|davinci|babbage", re.I)

# Bedrock cross-region inference profile prefixes, by region family.
_GEO_PREFIX = (("us-gov-", "us-gov."), ("us-", "us."), ("eu-", "eu."),
               ("ap-northeast-1", "jp."), ("ap-southeast-2", "au."),
               ("ap-", "apac."), ("ca-", "ca."))
_GEO_RE = re.compile(r"^(us-gov|us|eu|apac|jp|au|ca|global)\.")

_state: dict = {"sources": {}, "fingerprint": None, "refreshed_at": 0.0}
_flight = threading.Lock()


# ── public surface ──────────────────────────────────────────────────────────

def snapshot() -> dict:
    """{source: result} from the last finished refresh. Never blocks."""
    return _state["sources"]


def invalidate() -> None:
    """Make the next ``refresh_async`` re-list, whatever the TTL."""
    _state["refreshed_at"] = 0.0


def base_id(mid: str) -> str:
    """A Bedrock id without its cross-region prefix, for catalogue matching."""
    return _GEO_RE.sub("", mid or "")


def load_cache(cache_dir) -> None:
    """Seed the snapshot from disk so a restart paints the last-known list at
    once. Marked stale: the next refresh replaces it."""
    if _state["sources"] or not cache_dir:
        return
    try:
        data = json.loads((Path(cache_dir) / CACHE_NAME).read_text(encoding="utf-8"))
        sources = data.get("sources")
        if isinstance(sources, dict):
            for res in sources.values():
                if isinstance(res, dict):
                    res["stale"] = True
            _state["sources"] = sources
    except (OSError, ValueError, AttributeError):
        pass


def refresh_async(creds: dict, cache_dir=None, *, force=False) -> bool:
    """Start one background refresh when the held keys changed, the last one
    is older than TTL_S, or ``force``. Returns True when a worker started.

    ``creds`` = {slot: {"key", "base_url", "dialect"}} for the ring's attached
    keyed slots, read by the caller on its own thread.
    """
    fp = _fingerprint(creds)
    fresh = time.time() - _state["refreshed_at"] < TTL_S
    if not force and fresh and fp == _state["fingerprint"]:
        return False
    if not _flight.acquire(blocking=False):
        return False
    try:
        _start(creds, fp, cache_dir)
    except Exception:
        _flight.release()
        return False
    return True


def _start(creds, fp, cache_dir):
    threading.Thread(target=_worker, args=(creds, fp, cache_dir),
                     name="model-discovery", daemon=True).start()


def _worker(creds, fp, cache_dir):
    try:
        sources = run_probes(creds)
        _state.update(sources=sources, fingerprint=fp, refreshed_at=time.time())
        _write_cache(cache_dir, sources)
    except Exception:
        log.debug("model discovery failed", exc_info=True)
    finally:
        _flight.release()


def run_probes(creds: dict) -> dict:
    """Run every probe concurrently; {source: result}. Never raises."""
    jobs = {slot: (lambda s=slot, c=c: probe_keyed(s, c)) for slot, c in creds.items()}
    if (os.environ.get("AEDELGARD_GROUND") or "").strip().lower() != "none":
        jobs.update(bedrock=probe_bedrock, azure=probe_azure, vertex=probe_vertex)
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
        futures = {pool.submit(fn): name for name, fn in jobs.items()}
        for fut in concurrent.futures.as_completed(futures):
            name = futures[fut]
            try:
                res = fut.result()
            except Exception as e:  # a probe must never sink the others
                res = _result("error", f"probe failed: {type(e).__name__}")
            res["fetched_at"] = time.time()
            out[name] = res
    return out


def _fingerprint(creds) -> str:
    h = hashlib.sha256()
    for slot in sorted(creds):
        c = creds[slot] or {}
        h.update(f"{slot}\0{c.get('key', '')}\0{c.get('base_url', '')}\n".encode())
    return h.hexdigest()


def _write_cache(cache_dir, sources) -> None:
    if not cache_dir or not sources:
        return
    tmp = None
    try:
        d = Path(cache_dir)
        fd, tmp = tempfile.mkstemp(prefix=".discovery-", dir=d)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"sources": sources}, f)
        os.replace(tmp, d / CACHE_NAME)
        tmp = None
    except OSError:
        log.debug("could not write discovery cache", exc_info=True)
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def _result(status, note, models=None, **extra) -> dict:
    return {"status": status, "ok": status == "ok", "note": note,
            "models": models or [], **extra}


def _get(url, headers=None, timeout=_HTTP_TIMEOUT):
    """GET -> (status, json-or-None). Network errors raise."""
    import httpx
    r = httpx.get(url, headers=headers or {}, timeout=timeout)
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, body


# ── keyed providers ─────────────────────────────────────────────────────────

def probe_keyed(slot: str, cred: dict) -> dict:
    dialect = cred.get("dialect")
    base = (cred.get("base_url") or "").rstrip("/")
    key = cred.get("key") or ""
    if not base:
        return _result("absent", "no endpoint for this slot")
    try:
        if dialect == "anthropic":
            models = _list_anthropic(base, key)
        elif dialect == "gemini":
            models = _list_gemini(base, key)
        else:
            models = _list_openai(base, key)
    except _Rejected as e:
        return _result("error", f"the provider refused the model listing ({e})")
    except Exception as e:
        return _result("error", f"model listing unreachable ({type(e).__name__})")
    return _result("ok", f"{len(models)} models listed by the provider for this key", models)


class _Rejected(Exception):
    pass


def _check(status, body):
    if status in (401, 403):
        raise _Rejected(f"HTTP {status}")
    if status >= 400 or not isinstance(body, dict):
        raise RuntimeError(f"HTTP {status}")
    return body


def _list_anthropic(base, key):
    base = base[:-3] if base.endswith("/v1") else base
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    out, after = [], None
    for _ in range(10):
        url = base + "/v1/models?limit=1000" + (f"&after_id={after}" if after else "")
        body = _check(*_get(url, headers))
        for m in body.get("data") or []:
            if not isinstance(m, dict) or not m.get("id") or m.get("lifecycle") == "retired":
                continue
            caps = m.get("capabilities") or {}
            out.append(_row(m["id"], m.get("display_name"),
                            context_window=m.get("max_input_tokens"),
                            max_output_tokens=m.get("max_tokens"),
                            vision=((caps.get("image_input") or {}).get("supported")
                                    if caps else None),
                            deprecated=m.get("lifecycle") == "deprecated"))
        if not body.get("has_more") or not body.get("last_id"):
            break
        after = body["last_id"]
    return out


def _list_gemini(base, key):
    out, token = [], None
    for _ in range(10):
        url = base + "/models?pageSize=1000" + (f"&pageToken={token}" if token else "")
        body = _check(*_get(url, {"x-goog-api-key": key}))
        for m in body.get("models") or []:
            mid = (m.get("name") or "").removeprefix("models/")
            if (not mid or "generateContent" not in (m.get("supportedGenerationMethods") or [])
                    or _NOT_CHAT.search(mid)):
                continue
            out.append(_row(mid, m.get("displayName"),
                            context_window=m.get("inputTokenLimit"),
                            max_output_tokens=m.get("outputTokenLimit")))
        token = body.get("nextPageToken")
        if not token:
            break
    return out


def _list_openai(base, key):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = _check(*_get(base + "/models", headers))
    out = []
    for m in body.get("data") or []:
        mid = m.get("id") if isinstance(m, dict) else None
        if not mid or _NOT_CHAT.search(mid):
            continue
        caps = m.get("capabilities") if isinstance(m.get("capabilities"), dict) else {}
        if caps.get("completion_chat") is False:      # Mistral states it
            continue
        ctx = (m.get("max_context_length") or m.get("context_length")
               or m.get("context_window") or m.get("max_model_len"))
        out.append(_row(mid, m.get("name"), context_window=ctx,
                        vision=caps.get("vision") if "vision" in caps else None))
    return out


def _row(mid, label=None, *, context_window=None, max_output_tokens=None,
         vision=None, access="ready", meta_id=None, **extra) -> dict:
    row = {"id": mid, "label": label or mid, "access": access,
           "meta_id": meta_id or mid}
    if isinstance(context_window, int) and context_window > 0:
        row["context_window"] = context_window
    if isinstance(max_output_tokens, int) and max_output_tokens > 0:
        row["max_output_tokens"] = max_output_tokens
    if isinstance(vision, bool):
        row["vision"] = vision
    row.update({k: v for k, v in extra.items() if v is not None})
    return row


# ── AWS Bedrock ─────────────────────────────────────────────────────────────

def _aws_region(session):
    region = (os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
              or getattr(session, "region_name", None))
    if region:
        return region
    from harness import ground
    g = ground.detect()
    return g["region"] if g else None


def _profile_for(region, profiles):
    """The system inference profile to call a profile-only model through."""
    pref = next((p for r, p in _GEO_PREFIX if region.startswith(r)), None)
    for want in (pref, "global."):
        for pid in profiles:
            if want and pid.startswith(want):
                return pid
    return profiles[0] if profiles else None


def probe_bedrock(session_factory=None) -> dict:
    try:
        if session_factory is None:
            import boto3
            session_factory = boto3.Session
        session = session_factory()
        if session.get_credentials() is None:
            return _result("absent", "no AWS credentials on this host")
        region = _aws_region(session)
        if not region:
            return _result("absent", "AWS credentials found but no region set")
        client = session.client("bedrock", region_name=region)
    except ImportError:
        return _result("absent", "boto3 is not installed")
    except Exception as e:
        return _result("absent", f"no AWS credentials ({type(e).__name__})")
    try:
        summaries = client.list_foundation_models(byOutputModality="TEXT").get("modelSummaries") or []
    except Exception as e:
        return _result("error", f"this AWS identity cannot list Bedrock models ({type(e).__name__})",
                       region=region)
    profiles: dict[str, list[str]] = {}
    try:
        token = None
        for _ in range(20):
            kw = {"typeEquals": "SYSTEM_DEFINED", "maxResults": 1000}
            if token:
                kw["nextToken"] = token
            resp = client.list_inference_profiles(**kw)
            for p in resp.get("inferenceProfileSummaries") or []:
                if p.get("status", "ACTIVE") != "ACTIVE":
                    continue
                for m in p.get("models") or []:
                    mid = (m.get("modelArn") or "").rsplit("/", 1)[-1]
                    profiles.setdefault(mid, []).append(p["inferenceProfileId"])
            token = resp.get("nextToken")
            if not token:
                break
    except Exception:
        pass  # profiles are an addition; on-demand models still list

    candidates = []
    for s in summaries:
        mid = s.get("modelId") or ""
        if (s.get("modelLifecycle") or {}).get("status", "ACTIVE") != "ACTIVE":
            continue
        if "TEXT" not in (s.get("outputModalities") or []) or _NOT_CHAT.search(mid):
            continue
        types = s.get("inferenceTypesSupported") or []
        if "ON_DEMAND" in types:
            invoke = mid
        else:
            invoke = _profile_for(region, profiles.get(mid, []))
            if not invoke:
                continue  # provisioned-only: not callable without a purchase
        candidates.append((mid, invoke, s))

    access = _bedrock_access(client, [c[0] for c in candidates])
    models = []
    for mid, invoke, s in candidates:
        state, why = access.get(mid, ("unverified", None))
        models.append(_row(invoke, s.get("modelName"), access=state, meta_id=mid,
                           vision="IMAGE" in (s.get("inputModalities") or []),
                           maker=s.get("providerName"), access_note=why))
    ready = sum(1 for m in models if m["access"] == "ready")
    return _result("ok", f"{len(models)} text models in {region}, {ready} cleared for this account",
                   models, region=region)


def _bedrock_access(client, ids):
    """{modelId: (access, note)} from GetFoundationModelAvailability, a
    control-plane read (no inference). A role without that permission leaves
    every model 'unverified' after one refused call."""
    out = {}
    denied = threading.Event()

    def one(mid):
        if denied.is_set():
            return mid, ("unverified", None)
        try:
            a = client.get_foundation_model_availability(modelId=mid)
        except Exception as e:
            if "AccessDenied" in type(e).__name__ or "AccessDenied" in str(e):
                denied.set()
            return mid, ("unverified", None)
        agreement = (a.get("agreementAvailability") or {}).get("status")
        if a.get("regionAvailability") == "NOT_AVAILABLE":
            return mid, ("unavailable", "not offered in this region")
        if a.get("authorizationStatus") == "NOT_AUTHORIZED":
            return mid, ("needs_access", "this identity is not authorized for the model")
        if a.get("entitlementAvailability") == "NOT_AVAILABLE" or agreement in ("NOT_AVAILABLE", "PENDING", "ERROR"):
            return mid, ("needs_access", "model access or its offer agreement is not in place")
        return mid, ("ready", None)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for mid, res in pool.map(one, ids):
            out[mid] = res
    return out


# ── Azure (managed identity -> ARM deployments) ─────────────────────────────

_ARM = "https://management.azure.com"
_ARM_API = "2024-10-01"
AZURE_INFERENCE_RESOURCE = "https://cognitiveservices.azure.com"


def azure_token(resource: str, get=None) -> tuple[str, float] | None:
    """A managed-identity token for ``resource``: App Service / Container Apps
    (IDENTITY_ENDPOINT) first, then the VM metadata endpoint. None off Azure."""
    get = get or _get
    client_id = os.environ.get("AZURE_CLIENT_ID")
    endpoint, secret = os.environ.get("IDENTITY_ENDPOINT"), os.environ.get("IDENTITY_HEADER")
    try:
        if endpoint and secret:
            url = f"{endpoint}?api-version=2019-08-01&resource={resource}"
            headers = {"X-IDENTITY-HEADER": secret}
        else:
            url = ("http://169.254.169.254/metadata/identity/oauth2/token"
                   f"?api-version=2018-02-01&resource={resource}")
            headers = {"Metadata": "true"}
        if client_id:
            url += f"&client_id={client_id}"
        status, body = get(url, headers, _META_TIMEOUT)
    except Exception:
        return None
    if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
        return None
    try:
        expires = float(body.get("expires_on") or 0)
    except (TypeError, ValueError):
        expires = 0.0
    return body["access_token"], expires or time.time() + 3000


def _arm_pages(url, headers, get, limit=20):
    for _ in range(limit):
        status, body = get(url, headers)
        if status != 200 or not isinstance(body, dict):
            raise _Rejected(f"HTTP {status}")
        yield from body.get("value") or []
        url = body.get("nextLink")
        if not url:
            return


def probe_azure(get=None) -> dict:
    get = get or _get
    tok = azure_token(_ARM, get)
    if tok is None:
        return _result("absent", "no Azure managed identity on this host")
    headers = {"Authorization": f"Bearer {tok[0]}"}
    try:
        subs = os.environ.get("AZURE_SUBSCRIPTION_ID")
        sub_ids = [subs] if subs else [
            s["subscriptionId"] for s in _arm_pages(
                f"{_ARM}/subscriptions?api-version=2022-12-01", headers, get)
            if s.get("subscriptionId")][:10]
        models = []
        for sub in sub_ids:
            accounts = _arm_pages(
                f"{_ARM}/subscriptions/{sub}/providers/Microsoft.CognitiveServices/"
                f"accounts?api-version={_ARM_API}", headers, get)
            for acct in accounts:
                if acct.get("kind") not in ("OpenAI", "AIServices"):
                    continue
                props = acct.get("properties") or {}
                endpoint = ((props.get("endpoints") or {}).get("OpenAI Language Model Instance API")
                            or props.get("endpoint") or "")
                if not endpoint:
                    continue
                base = endpoint.rstrip("/") + "/openai/v1"
                for dep in _arm_pages(f"{_ARM}{acct['id']}/deployments?api-version={_ARM_API}",
                                      headers, get):
                    row = _azure_row(acct.get("name"), dep, base)
                    if row:
                        models.append(row)
    except _Rejected as e:
        return _result("error", f"the managed identity cannot list AI deployments ({e})")
    except Exception as e:
        return _result("error", f"Azure listing unreachable ({type(e).__name__})")
    return _result("ok", f"{len(models)} chat deployments visible to this identity", models)


def _azure_row(account, dep, base):
    props = dep.get("properties") or {}
    if props.get("provisioningState") not in (None, "Succeeded"):
        return None
    model = props.get("model") or {}
    name = model.get("name") or ""
    caps = props.get("capabilities") or {}
    if caps:
        if str(caps.get("chatCompletion", "")).lower() != "true":
            return None
    elif not name or _NOT_CHAT.search(name):
        return None
    ctx = caps.get("maxContextToken")
    ctx = int(ctx) if str(ctx or "").isdigit() else None
    out = caps.get("maxOutputToken")
    out = int(out) if str(out or "").isdigit() else None
    return _row(f"{account}/{dep.get('name')}", f"{name or dep.get('name')} · {account}",
                context_window=ctx, max_output_tokens=out, meta_id=name or dep.get("name"),
                base_url=base, access_note="deployment found; the data-plane role is checked on first use")


# ── GCP Vertex AI (Model Garden) ────────────────────────────────────────────

_GCE_META = "http://metadata.google.internal/computeMetadata/v1"
VERTEX_LIST = "https://aiplatform.googleapis.com/v1beta1/publishers/google/models"


def gcp_credentials(get=None) -> tuple[str, float, str | None] | None:
    """(token, expires_at, project) from Application Default Credentials when
    google-auth is installed, else from the GCE/Cloud Run metadata server."""
    try:
        import google.auth
        import google.auth.transport.requests
        creds, project = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds.refresh(google.auth.transport.requests.Request())
        exp = creds.expiry.timestamp() if getattr(creds, "expiry", None) else time.time() + 3000
        return creds.token, exp, project or os.environ.get("GOOGLE_CLOUD_PROJECT")
    except Exception:
        pass
    get = get or _get
    hdr = {"Metadata-Flavor": "Google"}
    try:
        status, body = get(f"{_GCE_META}/instance/service-accounts/default/token", hdr, _META_TIMEOUT)
        if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
            return None
        project = os.environ.get("GOOGLE_CLOUD_PROJECT")
        if not project:
            import httpx
            r = httpx.get(f"{_GCE_META}/project/project-id", headers=hdr, timeout=_META_TIMEOUT)
            project = r.text.strip() if r.status_code == 200 else None
    except Exception:
        return None
    return body["access_token"], time.time() + float(body.get("expires_in") or 3000), project


def probe_vertex(get=None, creds_fn=None) -> dict:
    get = get or _get
    creds = (creds_fn or gcp_credentials)()
    if creds is None:
        return _result("absent", "no Google Cloud credentials on this host")
    token, _exp, project = creds
    if not project:
        return _result("absent", "Google Cloud credentials found but no project")
    location = os.environ.get("VERTEX_LOCATION") or "global"
    headers = {"Authorization": f"Bearer {token}", "x-goog-user-project": project}
    models, page = [], None
    try:
        for _ in range(10):
            url = VERTEX_LIST + "?pageSize=200" + (f"&pageToken={page}" if page else "")
            body = _check(*get(url, headers))
            for m in body.get("publisherModels") or []:
                short = (m.get("name") or "").rsplit("/", 1)[-1]
                if (not short.startswith("gemini") or _NOT_CHAT.search(short)
                        or m.get("launchStage") not in ("GA", "PUBLIC_PREVIEW")):
                    continue
                models.append(_row(f"google/{short}", short, meta_id=short,
                                   preview=m.get("launchStage") == "PUBLIC_PREVIEW" or None))
            page = body.get("nextPageToken")
            if not page:
                break
    except _Rejected as e:
        return _result("error", f"this identity cannot list Vertex models ({e})", project=project)
    except Exception as e:
        return _result("error", f"Vertex listing unreachable ({type(e).__name__})", project=project)
    base = (f"https://aiplatform.googleapis.com/v1/projects/{project}/locations/"
            f"{location}/endpoints/openapi")
    for m in models:
        m["base_url"] = base
    return _result("ok", f"{len(models)} Gemini models in project {project}", models,
                   project=project)


# ── merge with the catalogue ────────────────────────────────────────────────

# Discovery source -> the provider name the catalogue rows use.
CATALOGUE_PROVIDER = {"gemini": "google"}
from harness.provider_table import GROUND  # noqa: E402
# Registry (provider class) name -> ground slot, for the doors that are no key slot.
GROUND_OF = {"bedrock-nova": "bedrock", "bedrock": "bedrock", "azure": "azure", "vertex": "vertex"}


def source_of(registry_name):
    """The discovery source a registry name is listed under (its ground slot, or itself)."""
    return GROUND_OF.get(registry_name, registry_name)


_GROUND_UNSUPPORTED = {
    "bedrock": "Available when the body runs with AWS credentials that can list Bedrock models.",
    "azure": "Available when the body runs on Azure with a managed identity that can read AI deployments.",
    "vertex": "Available when the body runs with Google Cloud credentials for a Vertex AI project.",
}
_ACCESS_NOTE = {
    "ready": "Listed live for this account",
    "unverified": "Listed live; account access not verified until first use",
    "needs_access": "Listed live, but this account has no access yet",
    "unavailable": "Not offered in this region",
}


def ring_creds(ring: dict, dotenv_path) -> dict:
    """{slot: {key, base_url, dialect}} for the ring's attached keyed slots."""
    from harness import keyring, provider_table
    creds = {}
    for slot in keyring.provider_slots(dotenv_path):
        rec = ring.get(slot)
        if not isinstance(rec, dict) or not keyring.slot_attached(ring, slot):
            continue
        prow = provider_table.row(slot, dotenv_path) or {}
        base = rec.get("base_url") or prow.get("base_url")
        if slot == "local":
            base = base or "http://localhost:11434/v1"
        if base:
            creds[slot] = {"key": rec.get("key") or "", "base_url": base,
                           "dialect": prow.get("dialect") or "openai"}
    return creds


def for_view(rows, ring, dotenv_path, *, registry_of, current=(None, None), health=None):
    """The picker's one call: start a background refresh if due (never waits),
    then fold the last finished results into ``rows``."""
    cache_dir = Path(dotenv_path).parent
    load_cache(cache_dir)
    refresh_async(ring_creds(ring, dotenv_path), cache_dir)
    merge(rows, snapshot(), registry_of=registry_of, current=current)
    for r in rows:
        if health is not None and "key_health" not in r:
            r["key_health"] = health(registry_of(r.get("provider")))
    return rows


def merge(rows: list[dict], sources: dict, *, registry_of, current=(None, None)) -> list[dict]:
    """Fold discovery results into catalogue rows (in place, returns rows).

    ``registry_of(provider_label)`` maps a catalogue provider name to the
    registry/slot name discovery is keyed by. For every source that answered:
    listed rows are marked live (provider-stated windows win), unlisted rows
    stop being selectable unless they are the current brain, and models the
    catalogue does not know are added with metadata borrowed from the
    catalogue row of the same underlying model when one exists.
    """
    for r in rows:  # ground rows start shut; a listing below opens them
        src = registry_of(r.get("provider"))
        if src in GROUND:
            r.update(key_present=False, selectable=False, availability="unsupported",
                     availability_note="Looking for cloud credentials on this machine…"
                     if src not in sources else "Not in this account's live model list.")
    by_meta: dict[str, dict] = {}
    for r in rows:
        for k in (r.get("id"), base_id(r.get("id") or "")):
            if k:
                by_meta.setdefault(k.lower(), r)
    for source, res in sources.items():
        if not isinstance(res, dict):
            continue
        is_ground = source in GROUND
        if not res.get("ok"):
            if is_ground:
                for r in rows:
                    if registry_of(r.get("provider")) == source:
                        r.update(selectable=False, key_present=False,
                                 availability="unsupported" if res.get("status") == "absent"
                                 else "needs_configuration",
                                 availability_note=_GROUND_UNSUPPORTED[source]
                                 if res.get("status") == "absent" else res.get("note"))
            continue
        found = {m["id"].lower(): m for m in res.get("models") or [] if m.get("id")}
        if source == "bedrock":
            found_base = {base_id(k): m for k, m in found.items()}
        seen = set()
        for r in rows:
            if registry_of(r.get("provider")) != source:
                continue
            rid = (r.get("id") or "").lower()
            m = found.get(rid)
            if m is None and source == "bedrock":
                m = found_base.get(base_id(rid))
            if m is None:
                if (source, r.get("id")) != tuple(current) and (
                        r.get("key_present") or is_ground):
                    r.update(selectable=False, live=False, availability="not_offered",
                             availability_note="Not in this account's live model list.")
                continue
            seen.add(m["id"].lower())
            _apply(r, m, source, res)
        provider = (rows and next((r.get("provider") for r in rows
                                   if registry_of(r.get("provider")) == source), None)) \
            or CATALOGUE_PROVIDER.get(source, source)
        for key, m in found.items():
            if key in seen:
                continue
            meta = by_meta.get((m.get("meta_id") or "").lower()) or by_meta.get(base_id(key))
            new = {k: v for k, v in (meta or {}).items()
                   if k in ("tier", "cost", "cost_str", "features", "capability_profile",
                            "chat", "tools", "context_window", "context_window_source",
                            "caching", "reasoning_effort", "modality", "good_for", "purpose",
                            "latency")}
            if not is_ground:
                new.update(key_present=True, selectable=True)
            new.update(id=m["id"], provider=provider, label=m.get("label") or m["id"],
                       note=("Found live on this account; metadata from Aedelsten's "
                             f"{meta.get('id')}." if meta else
                             "Found live on this account; no Aedelsten metadata yet."))
            _apply(new, m, source, res)
            rows.append(new)
    return rows


def _apply(row, m, source, res):
    access = m.get("access") or "ready"
    usable = access in ("ready", "unverified")
    note = _ACCESS_NOTE.get(access, "Listed live")
    if m.get("access_note"):
        note += f" ({m['access_note']})"
    row.update(live=True, access=access, availability_note=note + ".",
               availability="configured" if usable else "needs_configuration")
    if source in GROUND:
        row.update(key_present=usable, selectable=usable)
        for k in ("region", "project"):
            if res.get(k):
                row[k] = res[k]
        if m.get("base_url"):
            row["base_url"] = m["base_url"]
    if m.get("context_window"):
        row["context_window"] = m["context_window"]
        row["context_window_source"] = "provider"
    if m.get("max_output_tokens"):
        row.setdefault("modality", {})
        if isinstance(row["modality"], dict):
            row["modality"] = dict(row["modality"], max_output_tokens=m["max_output_tokens"])
    if isinstance(m.get("vision"), bool):
        row["provider_vision"] = m["vision"]
    if m.get("deprecated"):
        row["deprecated"] = True


def window_for(provider_registry: str, mid: str) -> int | None:
    """A provider-stated context window from the last discovery, if any."""
    res = snapshot().get(provider_registry)
    if not isinstance(res, dict):
        return None
    for m in res.get("models") or []:
        if m.get("id") == mid and m.get("context_window"):
            return int(m["context_window"])
    return None
