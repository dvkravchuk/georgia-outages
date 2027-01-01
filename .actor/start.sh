#!/bin/sh
# Starts the server on the Apify platform, which sets all these variables.
if [ -n "$APIFY_META_ORIGIN" ] && [ "$APIFY_META_ORIGIN" != STANDBY ]; then
  echo "This Actor is an MCP server. Do not start it by hand: connect an MCP client to $ACTOR_STANDBY_URL/mcp"
  exit 0
fi
# Energo-Pro and GWP answer only to Georgian addresses. %2C is a comma: GEORGIA_PROXIES is split at commas.
if [ -z "$GEORGIA_PROXIES" ] && [ -n "$APIFY_PROXY_PASSWORD" ]; then
  export GEORGIA_PROXIES="http://groups-RESIDENTIAL%2Ccountry-GE:$APIFY_PROXY_PASSWORD@$APIFY_PROXY_HOSTNAME:$APIFY_PROXY_PORT"
fi
export HOST=0.0.0.0 PORT="${ACTOR_WEB_SERVER_PORT:-8000}"
exec georgia-outages --http
