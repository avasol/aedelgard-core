"""Azure DevOps pull requests in the strip over the conversation, beside
GitHub's (tower/static/signal-prs.js, harness/azure_life.py). Set
AE_SHOTS=<folder> to keep screenshots."""
from __future__ import annotations

from harness import azure_life, azure_wake as aw
from test_prs_strip_browser import _open, _pulse, _shot, _t, board  # noqa: F401 - board is the fixture

BASE = {"resourceContainers": {"account": {"baseUrl": "https://dev.azure.com/fabrikam/"}}}
REPO = {"name": "Web", "project": {"name": "Fiber"}, "remoteUrl": "https://dev.azure.com/fabrikam/Fiber/_git/Web"}


def _azure(root, monkeypatch):
    monkeypatch.setenv("AEDELGARD_AZURE_WAKE", "webhook")
    monkeypatch.setenv("AZURE_DEVOPS_WEBHOOK_SECRET", "pw")
    monkeypatch.setenv("AEDELGARD_AZURE_WAKE_CAP_USD", "2")
    aw.configure(root)
    aw.watch("fabrikam/fiber/web#12")
    pull = {"pullRequestId": 12, "title": "Search the shuttle log", "status": "active", "repository": REPO,
            "createdBy": {"displayName": "Ann"}, "creationDate": _t(70),
            "lastMergeSourceCommit": {"commitId": "c0ffee12"}, "reviewers": []}
    azure_life.hear(dict(BASE, eventType="git.pullrequest.created", resource=pull))
    azure_life.hear(dict(BASE, eventType="build.complete", resource={
        "id": 5, "status": "completed", "result": "failed", "definition": {"id": 7, "name": "CI"},
        "sourceBranch": "refs/pull/12/merge", "repository": {"name": "Web"}, "project": {"name": "Fiber"},
        "startTime": _t(60), "finishTime": _t(52)}))
    azure_life.hear(dict(BASE, eventType="git.pullrequest.updated",
                         resource=dict(pull, reviewers=[{"id": "b", "vote": -5, "displayName": "Bo"}])))


def test_azure_prs_stand_beside_githubs(board, monkeypatch):
    _azure(board, monkeypatch)
    try:
        def fn(page):
            _pulse(page)
            page.wait_for_selector("#aePrs .pr-seg[data-source=azure]")
            label = page.locator(".pr-label").inner_text()
            segs = page.locator(".pr-seg").all_inner_texts()
            _shot(page, "strip-azure")
            page.click(".pr-open")
            row = page.locator(".pr-row[data-source=azure]")
            row.locator(".pr-more").click()
            _shot(page, "lifelines-azure")
            return label, segs, row.inner_text(), page.locator(".pr-foot").inner_text()
        (label, segs, row, foot), errors, _ = _open(fn)
    finally:
        aw.configure(None)
    assert errors == []
    say = [" ".join(s.split()) for s in segs]
    assert label == "From GitHub and Azure DevOps"
    assert say[:3] == [s for s in say[:3] if s.startswith("loom #")]           # GitHub's first, as before
    assert say[3] == "web #12 1 of 1 checks failed, changes requested"
    assert "Search the shuttle log" in row and "Azure DevOps" in row and "CI failed" in row and "Bo asked for changes" in row
    assert "from GitHub's and Azure DevOps's reports" in foot and "Every seal holds" in foot
