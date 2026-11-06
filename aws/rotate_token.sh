#!/usr/bin/env bash
# Swaps the GitHub PAT on both feed Lambdas, keeping every other env var, then forces a run of
# each. deploy.sh would also do it, but it wants every key exported again; this needs only the
# new token.
#
#   GITHUB_TOKEN=github_pat_... ./aws/rotate_token.sh
#
# The token: fine-grained, owner bull88protocol, only aurum, Contents: Read and write, nothing
# else. Give it a long expiry — the first one took GitHub's 30-day default, and both feeds
# failed silently for 11 days when it lapsed.
set -euo pipefail

: "${GITHUB_TOKEN:?set GITHUB_TOKEN to the new fine-grained PAT}"
REGION=${REGION:-$(aws configure get region || echo us-east-1)}
REPO=${GITHUB_REPO:-bull88protocol/aurum}

# The repo is public, so any valid token can read it; test the write. An empty blob request is
# rejected for its body (422) only once the token may write; otherwise 401 or 403.
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H "Authorization: Bearer $GITHUB_TOKEN" \
  -H "Accept: application/vnd.github+json" "https://api.github.com/repos/$REPO/git/blobs" -d '{}')
[ "$code" = 422 ] || { echo "token cannot write to $REPO (HTTP $code); nothing changed"; exit 1; }
echo "==> token can write to $REPO"

TMP="$(mktemp -d)"; chmod 700 "$TMP"
trap 'rm -rf "$TMP"' EXIT

for fn in aurum-brief-feed aurum-fred-feed; do
  aws lambda get-function-configuration --function-name "$fn" --region "$REGION" \
      --query Environment.Variables --output json \
    | python3 -c 'import json,os,sys; v=json.load(sys.stdin); v["GITHUB_TOKEN"]=os.environ["GITHUB_TOKEN"]; print(json.dumps({"Variables":v}))' \
    > "$TMP/env.json"
  aws lambda update-function-configuration --function-name "$fn" --region "$REGION" \
    --environment "file://$TMP/env.json" --no-cli-pager >/dev/null
  aws lambda wait function-updated --function-name "$fn" --region "$REGION"
  echo "==> $fn: token swapped"
done

# Not /dev/stdout: when stdout is a file, the CLI reopens and truncates it, eating the lines above.
for fn in aurum-brief-feed aurum-fred-feed; do
  echo "==> invoking $fn"
  aws lambda invoke --function-name "$fn" --region "$REGION" --payload '{"force":true}' \
    --cli-binary-format raw-in-base64-out --no-cli-pager "$TMP/out.json" >/dev/null
  cat "$TMP/out.json"; echo
done
