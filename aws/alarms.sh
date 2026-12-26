#!/usr/bin/env bash
# Emails you when a feed keeps failing. Idempotent: run it again to change the thresholds or
# resend a lost confirmation.
#
#   ALERT_EMAIL=you@example.com ./aws/alarms.sh
#
# One SNS topic, one alarm per feed on the Lambda's Errors metric. A failed run publishes nothing
# and the last good feed stays up, so one failure is harmless and invisible; users only notice
# once the feed ages out of the app (brief 26h, FRED 10 days). The thresholds sit in between:
# brief 2 failed runs in 24h (of 3 a day), FRED 3 (of 5 on a weekday). Without this, the expired
# PAT of 2026-10-24 failed every run of both feeds for 11 days before anyone saw it.
#
# The address is never written into this public repo. AWS emails a confirmation link the first
# time and delivers nothing until it is clicked.
set -euo pipefail

: "${ALERT_EMAIL:?set ALERT_EMAIL to the address that should get the alerts}"
REGION=${REGION:-$(aws configure get region || echo us-east-1)}
TOPIC=${TOPIC:-aurum-feed-alerts}

TOPIC_ARN=$(aws sns create-topic --name "$TOPIC" --region "$REGION" --query TopicArn --output text)
echo "==> topic $TOPIC_ARN"

SUB=$(aws sns list-subscriptions-by-topic --topic-arn "$TOPIC_ARN" --region "$REGION" \
  --query "Subscriptions[?Endpoint=='$ALERT_EMAIL'] | [0].SubscriptionArn" --output text)
if [[ "$SUB" == arn:* ]]; then
  echo "==> already subscribed and confirmed"
else
  aws sns subscribe --topic-arn "$TOPIC_ARN" --protocol email \
    --notification-endpoint "$ALERT_EMAIL" --region "$REGION" --no-cli-pager >/dev/null
  echo "==> confirmation emailed; nothing is delivered until its link is clicked"
fi

alarm() {  # <function> <failed runs in 24h>
  aws cloudwatch put-metric-alarm --region "$REGION" \
    --alarm-name "$1-failing" \
    --alarm-description "$1 failed $2+ runs in 24h; the app is serving the last good feed. \
Check: aws logs tail /aws/lambda/$1 --since 24h. HTTP 401 = the GitHub PAT expired, \
swap it with aws/rotate_token.sh." \
    --namespace AWS/Lambda --metric-name Errors --dimensions Name=FunctionName,Value="$1" \
    --statistic Sum --period 3600 --evaluation-periods 24 --datapoints-to-alarm "$2" \
    --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold \
    --treat-missing-data notBreaching \
    --alarm-actions "$TOPIC_ARN" --ok-actions "$TOPIC_ARN"
  echo "==> alarm $1-failing: $2 failed runs in 24h"
}
alarm aurum-brief-feed 2
alarm aurum-fred-feed 3
