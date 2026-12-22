"""A delete or a publish that lands on someone else's machine asks first (2026-12-22).

Measured on 1.30.10-mind: `terraform destroy`, `kubectl delete`,
`gh repo delete --yes`, `aws s3 rm --recursive` and `npm publish` matched no
red pattern, fell through to the yellow default and ran without asking. They
are red now. Every other unknown command keeps its yellow default.
"""
import pytest

from harness import safety
from harness.safety import classify_command as c

DELETES = [
    "terraform destroy -auto-approve",
    "terraform -chdir=infra destroy",
    "terraform apply -destroy -auto-approve",
    "tofu destroy",
    "pulumi destroy --yes",
    "cdk destroy --all",
    "sam delete --no-prompts",
    "serverless remove",
    "kubectl delete ns prod",
    "kubectl -n prod delete pod x",
    "helm uninstall web",
    "gh repo delete me/x --yes",
    "gh release delete v1 --yes",
    "gh -R me/x secret delete TOKEN",
    "gh api -X DELETE repos/me/x",
    "gh api repos/me/x --method=DELETE",
    "aws s3 rm s3://b --recursive",
    "aws --profile prod --region eu-north-1 s3 rm s3://b/k",
    "aws --no-cli-pager s3 rm s3://b/k",
    "aws s3 sync . s3://b --delete",
    "aws s3api delete-bucket --bucket b",
    "aws rds delete-db-instance --db-instance-identifier x",
    "aws lambda delete-function --function-name f",
    "aws dynamodb delete-item --table-name t --key x",
    "aws ec2 terminate-instances --instance-ids i-1",
    "aws --region eu-north-1 ec2 terminate-instances --instance-ids i-1",
    "aws sqs purge-queue --queue-url u",
    "gcloud compute instances delete vm-1 --quiet",
    "gcloud storage rm gs://b/k",
    "gsutil -m rm -r gs://b",
    "az group delete --name g --yes",
    "git push origin --delete feature",
    "git -C /repo push -d origin feature",
    "git push origin :feature",
    "git push --mirror backup",
    'psql "$DATABASE_URL" -c "drop table users"',
    "psql -h db.example -c 'DELETE FROM users'",
    "mysql -e 'TRUNCATE TABLE users'",
    "dropdb prod",
    "curl -X DELETE https://api.example.com/v1/things/3",
    "curl -s --request DELETE https://api.example.com/v1/things/3",
]

PUBLISHES = [
    "npm publish",
    "npm publish --access public",
    "pnpm -r publish",
    "yarn npm publish",
    "cargo publish",
    "twine upload dist/*",
    "python3 -m twine upload dist/*",
    "poetry publish --build",
    "uv publish",
    "gem push x.gem",
    "docker push me/x:latest",
    "gh release create v1 --notes x",
    "gh release upload v1 a.zip",
    "gh gist create notes.md",
    "gh repo create me/x --public",
    "gh repo edit me/x --visibility public",
    "aws s3 cp a.html s3://b/ --acl public-read",
]


@pytest.mark.parametrize("cmd", DELETES + PUBLISHES)
def test_a_remote_delete_or_publish_asks(cmd):
    assert c(cmd) == "red", cmd


@pytest.mark.parametrize("cmd", [
    "cd infra && terraform destroy -auto-approve",
    "AWS_PROFILE=prod aws s3 rm s3://b/k",
    "sudo docker push me/x",
    "/usr/local/bin/kubectl delete ns prod",
    'bash -c "kubectl delete ns prod"',
    "echo $(gh repo delete me/x --yes)",
    "kubectl get pods -o name | xargs kubectl delete",
    "for b in a b; do aws s3 rm s3://$b --recursive; done",
])
def test_the_same_act_in_another_spelling_asks(cmd):
    assert c(cmd) == "red", cmd


def test_a_trusted_repo_does_not_step_it_down(monkeypatch):
    monkeypatch.setattr(safety, "is_in_trusted_repo", lambda wd: True)
    assert c("git push origin --delete feature", working_dir="/repo") == "red"
    assert c("npm publish", working_dir="/repo") == "red"


@pytest.mark.parametrize("cmd", [
    # reads and previews
    "terraform plan -destroy", "terraform apply", "kubectl get pods",
    "kubectl describe pod delete-me", "gh release view v1", "gh api repos/me/x",
    "gh pr view 3 --json body", "gcloud compute instances list",
    "psql -c 'select * from users'",
    "npm install publish", "npm run build", "docker build -t me/x .", "docker pull me/x",
    "curl https://api.example.com/delete",
    # everyday sends that were yellow on purpose
    "git push origin main", "git push -u origin feature/delete-button",
    "git push origin HEAD:main", "gh pr create --title x --body y",
    "gh pr merge 3 --squash", "sam deploy", "aws s3 sync . s3://b",
    "aws s3 cp delete-me.txt s3://b/", "aws dynamodb put-item --table-name t",
    # this machine's own service
    "curl -X DELETE http://127.0.0.1:8080/api/thing/3",
    "curl -X DELETE http://localhost:8080/api/thing/3",
    # unknown commands
    "python3 cleanup.py", "make release", "some-unknown-tool --go",
])
def test_everything_else_still_runs(cmd):
    assert c(cmd) in ("green", "yellow"), cmd


@pytest.mark.parametrize("cmd", [
    'git commit -m "stop terraform destroy; npm publish by hand"',
    "grep -rn 'kubectl delete' docs",
    'echo "then npm publish"',
])
def test_a_mention_is_not_an_act(cmd):
    assert c(cmd) in ("green", "yellow"), cmd


def test_the_card_says_what_kind_it_is():
    for cmd in ("gh repo delete me/x --yes", "cd infra && terraform destroy",
                "npm publish"):
        assert safety.red_kind(cmd) == "remote", cmd
        assert "outside this machine" in safety.card_reason(cmd, "red")
