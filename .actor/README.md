# Georgia Power, Gas & Water Outages MCP

Ask your AI assistant: "Is there a power cut at 141 Pushkin Street in Batumi?" This MCP server checks the lists of the Georgian (the country) power, gas and water suppliers and answers for that address: what is off now, what is announced, and when it ends.

- Addresses in English, Russian or Georgian.
- Power and gas all over the country. Water in Tbilisi, in Batumi (partly) and in most other towns.
- Read-only. No accounts or keys besides your Apify token.

## Connect

The address is on the **Server** tab of this page: `https://dvkravchuk--georgia-outages-mcp.apify.actor/mcp`. Send your [Apify API token](https://console.apify.com/settings/integrations) as a Bearer token:

```json
{
  "mcpServers": {
    "georgia-outages": {
      "type": "http",
      "url": "https://dvkravchuk--georgia-outages-mcp.apify.actor/mcp",
      "headers": { "Authorization": "Bearer <APIFY_TOKEN>" }
    }
  }
}
```

Nothing has to be started by hand. The first request after a pause takes a few seconds longer, while the server starts.

## Tool

`check_outages(city, street, house, village)`. Only `city` is required. For a village, `city` is its municipality centre.

For "Batumi, Pushkin 141":

```json
{
  "address": { "city": "Batumi", "street": "улица Александра Пушкина", "house": "141", "street_ka": "ალექსანდრე პუშკინის ქუჩა" },
  "power": { "status": "clear", "checked": ["Energo-Pro"] },
  "gas": {
    "status": "outage",
    "outages": [{ "start": "2026-12-27T09:41+04:00", "end": "2026-12-27T13:41+04:00", "type": "emergency", "source": "SOCAR", "match": "exact" }],
    "checked": ["SOCAR"]
  },
  "water": { "status": "unknown", "reason": "Batumi Water publishes no list of outages. …", "checked": ["Batumi Status"] }
}
```

- `status`: `outage`, `clear` (the suppliers list none) or `unknown` (a supplier did not answer or does not publish every outage). `unknown` never means that there are no outages.
- `match`: `exact`, or `possible` with the Georgian `notice` to judge by.

## Sources

| | Power | Gas | Water |
|---|---|---|---|
| Tbilisi | Telasi, Energo-Pro | – | GWP |
| Batumi, Khelvachauri | Energo-Pro | SOCAR | Batumi Status |
| Rest of Adjara | Energo-Pro | SOCAR | – |
| Rustavi, Mtskheta, Gardabani | Energo-Pro | SOCAR | – |
| Other towns | Energo-Pro | SOCAR | UWSC |

This is an unofficial tool, not connected with the suppliers. Their sites can change without notice.

## Cost

- **Outage check**: one event for each call in which at least one supplier answered. An address that is not found costs nothing. The price is on the **Pricing** tab.
- **Platform usage** of the run that serves you, billed by Apify: computing time while the server is up, and proxy traffic. Energo-Pro and GWP answer only to Georgian addresses, so they are asked through Apify's residential proxy. Answers are kept for 5 minutes.

## Source code

[github.com/dvkravchuk/georgia-outages-mcp](https://github.com/dvkravchuk/georgia-outages-mcp). Report problems there or on the **Issues** tab.

Street data: © OpenStreetMap contributors, [ODbL 1.0](https://www.openstreetmap.org/copyright), compiled by [gatishva-bot](https://github.com/dispbd/gatishva-bot).
