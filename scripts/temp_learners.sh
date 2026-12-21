#!/usr/bin/env bash
# =============================================================================
# Temporary LEARNER accounts for testing StreamDojo (e.g. a Live Dojo trial with real people).
#   - learners group ONLY: they can watch, practise and join Live Dojo - no instructor screens
#   - dummy addresses at example.com (a reserved domain: never reaches a real person), no invite email
#   - a strong random password each, printed here in your terminal only: send each one privately
#   - temporary: run the same script with "delete" afterwards and every one of them is removed
#
# Usage:   bash scripts/temp_learners.sh create 5      # make tester1..tester5 (run again = new passwords)
#          bash scripts/temp_learners.sh delete 5      # remove them when the test is over
# Needs:   the AWS CLI signed in (aws login)
# =============================================================================
set -euo pipefail

ACTION="${1:-}"
COUNT="${2:-5}"
PROFILE_ARG=()
[ -n "${PROFILE:-}" ] && PROFILE_ARG=(--profile "$PROFILE")   # optional: PROFILE=streamdojo bash scripts/temp_learners.sh ...
REGION="eu-west-2"
STACK="streamdojo-dev"

# ${arr[@]+"${arr[@]}"}: expands to nothing when the list is empty (macOS bash 3.2 treats a bare empty list as an error)
aws_() { aws "$@" ${PROFILE_ARG[@]+"${PROFILE_ARG[@]}"} --region "$REGION"; }

if [ "$ACTION" != "create" ] && [ "$ACTION" != "delete" ]; then
  echo "Usage: bash scripts/temp_learners.sh create|delete [how many, default 5]"
  exit 1
fi
if ! [[ "$COUNT" =~ ^[0-9]+$ ]] || [ "$COUNT" -lt 1 ] || [ "$COUNT" -gt 30 ]; then
  echo "How many: a number from 1 to 30"; exit 1
fi

POOL=$(aws_ cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
echo "User pool: $POOL"
echo

new_password() {                     # 14 random letters/digits + a fixed tail that meets the pool's rules
  echo "Dojo-$(openssl rand -base64 30 | tr -dc 'A-Za-z0-9' | cut -c1-14)-7k!"
}

for i in $(seq 1 "$COUNT"); do
  email="tester${i}@example.com"
  name="Tester ${i}"
  if [ "$ACTION" = "delete" ]; then
    if aws_ cognito-idp admin-get-user --user-pool-id "$POOL" --username "$email" >/dev/null 2>&1; then
      aws_ cognito-idp admin-delete-user --user-pool-id "$POOL" --username "$email"
      echo "$name: deleted"
    else
      echo "$name: not found (already deleted)"
    fi
    continue
  fi

  password=$(new_password)
  if aws_ cognito-idp admin-get-user --user-pool-id "$POOL" --username "$email" >/dev/null 2>&1; then
    echo "$name: already exists - new password set"
  else
    aws_ cognito-idp admin-create-user --user-pool-id "$POOL" --username "$email" \
      --user-attributes Name=email,Value="$email" Name=email_verified,Value=true Name=name,Value="$name" \
      --message-action SUPPRESS >/dev/null
    echo "$name: created"
  fi
  aws_ cognito-idp admin-set-user-password --user-pool-id "$POOL" --username "$email" \
    --password "$password" --permanent                      # no "change your password" step
  aws_ cognito-idp admin-add-user-to-group --user-pool-id "$POOL" --username "$email" --group-name learners
  echo "  Email:    $email"
  echo "  Password: $password"
  echo
done

if [ "$ACTION" = "create" ]; then
  echo "Sign in at: $(aws_ cloudformation describe-stacks --stack-name "$STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='SiteUrl'].OutputValue" --output text)"
  echo "When the test is over:  bash scripts/temp_learners.sh delete $COUNT"
fi
