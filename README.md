# georgia-outages-mcp

MCP server that tells whether an address in Georgia (the country) has a current or announced power, gas or water outage. The address can be in Russian, English or Georgian. Read-only, no accounts or keys.

**[Try it on Apify](https://apify.com/dvkravchuk/georgia-outages-mcp)**: hosted, nothing to install. It needs an Apify account.

One tool, `check_outages(city, street, house, village)`. For a village, `city` is its municipality centre. It returns compact JSON, and the agent words the answer in the language of the conversation. For "Батуми, Пушкина 141":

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

- `status`: `outage`, `clear` (the suppliers list none) or `unknown` (a supplier failed, is not connected or does not publish every outage; `reason` tells which).
- `failed` and `errors`: the suppliers that did not answer, and why.
- `as_of`: such a supplier's outages come from its last list, read at that time (at most 24 hours old, kept in memory until a restart). An old list can show an outage, never `clear`.
- `match`: `exact`, or `possible` with the Georgian `notice` to judge by.
- An address that cannot be looked up gives `error`, `hint` and sometimes `options`.

## Run

In MCPHub or any other MCP client (needs [uv](https://docs.astral.sh/uv/)):

```json
{ "georgia-outages": { "command": "uvx", "args": ["--from", "git+https://github.com/dvkravchuk/georgia-outages-mcp", "georgia-outages"] } }
```

Check one address from the terminal:

```sh
uvx --from git+https://github.com/dvkravchuk/georgia-outages-mcp georgia-outages Батуми "Пушкина 141"
```

`georgia-outages --http` serves streamable HTTP on `127.0.0.1:8000/mcp` (`HOST` and `PORT` change that). It has no authorization of its own.

Tests: `uv run python -m unittest`.

On [Apify](https://apify.com) the repository builds as a Server Actor: `.actor/` has the definition, the Dockerfile and the start script, which sends Energo-Pro and GWP through Apify's residential proxy in Georgia. There each answered call reports the event `outage-check`, which costs nothing while the Actor has no price.

## Georgian proxies

Energo-Pro and GWP are reported to answer only to Georgian IP addresses. If the server runs elsewhere, list one or more Georgian proxies in `GEORGIA_PROXIES`, separated by commas, spaces or new lines:

```json
{
  "georgia-outages": {
    "command": "uvx",
    "args": ["--from", "git+https://github.com/dvkravchuk/georgia-outages-mcp", "georgia-outages"],
    "env": { "GEORGIA_PROXIES": "http://203.0.113.10:8080, http://user:password@203.0.113.20:3128, 203.0.113.30:80" }
  }
}
```

- Only HTTP proxies that allow HTTPS (`CONNECT`) work. SOCKS does not. Without a scheme, `http://` is assumed. A `%`, `@` or `:` in a password must be percent-encoded.
- `direct` in the list means no proxy, for example `"203.0.113.10:8080, direct"`.
- Only Energo-Pro and GWP use this list. The other suppliers are asked as before. `HTTPS_PROXY` still sends them through a proxy, so remove it if it was there for Energo-Pro.
- Without `GEORGIA_PROXIES` nothing changes: `HTTPS_PROXY` is used if it is set, otherwise the connection is direct.
- Restart the server after a change.

How it tries: the proxy that worked last goes first. If it has not answered in 1.5 seconds, the next one is started beside it, and so on round the list, at most 3 connections per proxy. The first good answer wins and the rest are dropped. After a 404, 502, 503 or 504 the same proxy gets up to 3 tries, because Energo-Pro itself sometimes answers 404. After 50 seconds without an answer the supplier is reported in `failed`.

The other suppliers are asked without these proxies, and also more than once: at most 4 tries within 50 seconds. A second try starts beside the first after 7 seconds of silence, or 1, 2 and 4 seconds after a failure.

To check a proxy, run this from the server; it should print 200:

```sh
curl -sS -m 20 -x http://203.0.113.10:8080 -o /dev/null -w '%{http_code} %{time_total}s\n' \
  -H 'Content-Type: application/json' -d '{"search":""}' https://my.energo-pro.ge/owback/searchAlerts
```

Free proxies come and go, so list several. The requests are public and encrypted, but do not send anything private through them.

## Sources

| | Power | Gas | Water |
|---|---|---|---|
| Tbilisi | Telasi, Energo-Pro | – | GWP |
| Batumi, Khelvachauri | Energo-Pro | SOCAR | Batumi Status |
| Rest of Adjara | Energo-Pro | SOCAR | – |
| Rustavi, Mtskheta, Gardabani | Energo-Pro | SOCAR | – |
| Other towns | Energo-Pro | SOCAR | UWSC |

## Limits

- Water in Batumi: the water company publishes no list. The server reads [Batumi Status](https://t.me/batumi_status_ka), an unofficial Telegram channel that passes on what the company and the local media announce. Smaller outages may be missing, so finding none gives `unknown`, never `clear`. A notice that names a district or "the streets nearby" is shown as `possible` for every address in the city.
- The sources are the suppliers' own site endpoints and can change without notice. `unknown` never means that there are no outages.
- Streets of Tbilisi, Batumi, Kutaisi, Rustavi, Zugdidi, Gori, Poti and Telavi come from a built-in directory. Elsewhere names are compared by sound.
- Energo-Pro lists at most 100 notices per search, the latest start first. So it is asked for the city as well as for everything. If the lists still do not go back 24 hours, the status is `unknown` instead of `clear`.
- All announced outages are shown, however far ahead, at most 30 per service.
- Answers are cached for 5 minutes, in memory, per supplier and city.

## Street data

`georgia_outages/streets.json`: © OpenStreetMap contributors, [ODbL 1.0](https://www.openstreetmap.org/copyright), compiled by [gatishva-bot](https://github.com/dispbd/gatishva-bot).
