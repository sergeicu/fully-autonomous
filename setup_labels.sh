#!/usr/bin/env bash
set -euo pipefail

# Check for GITHUB_TOKEN
if [ -z "${GITHUB_TOKEN:-}" ]; then
    echo "ERROR: GITHUB_TOKEN environment variable is not set."
    exit 1
fi

REPO="sergeicu/fully-autonomous"
API="https://api.github.com/repos/${REPO}/labels"

echo "Creating labels on ${REPO}..."

create_label() {
    local name="$1"
    local color="$2"
    local description="$3"

    echo -n "  Creating label '$name'... "

    HTTP_CODE=$(curl -s -o /tmp/label_response.json -w "%{http_code}" \
        -X POST "${API}" \
        -H "Authorization: token ${GITHUB_TOKEN}" \
        -H "Accept: application/vnd.github.v3+json" \
        -d "{\"name\":\"${name}\",\"color\":\"${color}\",\"description\":\"${description}\"}")

    if [ "$HTTP_CODE" = "201" ]; then
        echo "created"
    elif [ "$HTTP_CODE" = "422" ]; then
        echo "already exists (OK)"
    else
        echo "failed (HTTP $HTTP_CODE)"
        cat /tmp/label_response.json
    fi
}

# Agent workflow labels
create_label "agent::ready" "5843AD" "Ready for autonomous agent"
create_label "agent::question" "7B68EE" "Question for agent to answer"
create_label "agent::processing" "22863A" "Agent is working on this"
create_label "agent::done" "2E8B57" "Agent completed work"
create_label "agent::failed" "CB2431" "Agent failed to complete"

echo ""
echo "Done! Labels created on https://github.com/${REPO}"
echo ""
echo "To trigger the agent, add the 'agent::ready' label to any issue."

# Cleanup
rm -f /tmp/label_response.json
