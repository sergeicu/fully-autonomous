#!/usr/bin/env bash
set -euo pipefail

# Check for GITHUB_TOKEN
if [ -z "${GITHUB_TOKEN:-}" ]; then
    echo "ERROR: GITHUB_TOKEN environment variable is not set."
    exit 1
fi

# Check for python3
if ! command -v python3 &> /dev/null; then
    echo "ERROR: python3 is not installed."
    exit 1
fi

# Read repos from config.yaml using Python
CONFIG_FILE="config.yaml"
REPOS=$(python3 -c "
import yaml
with open('$CONFIG_FILE') as f:
    config = yaml.safe_load(f)
for repo in config['github']['repos']:
    print(repo['owner'] + '/' + repo['repo'])
")

create_label() {
    local repo="$1"
    local name="$2"
    local color="$3"
    local description="$4"
    local api="https://api.github.com/repos/${repo}/labels"

    echo -n "  Creating label '$name'... "

    HTTP_CODE=$(curl -s -o /tmp/label_response.json -w "%{http_code}" \
        -X POST "${api}" \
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

for REPO in $REPOS; do
    echo "Creating labels on ${REPO}..."

    # Agent workflow labels
    create_label "$REPO" "agent::ready" "5843AD" "Ready for autonomous agent"
    create_label "$REPO" "agent::question" "7B68EE" "Question for agent to answer"
    create_label "$REPO" "agent::processing" "22863A" "Agent is working on this"
    create_label "$REPO" "agent::done" "2E8B57" "Agent completed work"
    create_label "$REPO" "agent::failed" "CB2431" "Agent failed to complete"

    echo ""
    echo "Done! Labels created on https://github.com/${REPO}"
    echo ""
done

echo "All repos processed."
echo ""
echo "To trigger the agent, add the 'agent::ready' label to any issue."

# Cleanup
rm -f /tmp/label_response.json