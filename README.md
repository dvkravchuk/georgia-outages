# georgia-outages

MCP server that tells whether an address in Georgia (the country) has a current or announced power, gas or water outage. The address can be in Russian, English or Georgian. Read-only, no accounts or keys.

One tool, `check_outages(city, street, house, village)`. For a village, `city` is its municipality centre. Answers are short and in plain English, and the tool asks the model to reply in the language of the conversation:

```
> Батуми, Пушкина 141
Batumi, улица Александра Пушкина (ალექსანდრე პუშკინის ქუჩა) 141
Power: no outages found (Energo-Pro)
Gas: 2026-12-27 09:41 to 13:41, emergency (SOCAR)
Water: no data, Batumis Tskali is not connected, hotline 1152
```

## Run

In MCPHub or any other MCP client (needs [uv](https://docs.astral.sh/uv/)):

```json
{ "georgia-outages": { "command": "uvx", "args": ["--from", "git+https://github.com/dvkravchuk/georgia-outages", "georgia-outages"] } }
```

Check one address from the terminal:

```sh
uvx --from git+https://github.com/dvkravchuk/georgia-outages georgia-outages Батуми "Пушкина 141"
```

`georgia-outages --http` serves streamable HTTP on `127.0.0.1:8000/mcp` (`HOST` and `PORT` change that). It has no authorization of its own.

Tests: `uv run python -m unittest`.

## Sources

| | Power | Gas | Water |
|---|---|---|---|
| Tbilisi | Telasi, Energo-Pro | – | GWP |
| Batumi and Adjara | Energo-Pro | SOCAR | – |
| Rustavi, Mtskheta, Gardabani | Energo-Pro | SOCAR | – |
| Other towns | Energo-Pro | SOCAR | UWSC |

## Limits

- The sources are the suppliers' own site endpoints and can change without notice. "Does not answer" means a supplier is silent, not that there are no outages.
- GWP is reported to answer only from Georgia.
- Streets of Tbilisi, Batumi, Kutaisi, Rustavi, Zugdidi, Gori, Poti and Telavi come from a built-in directory. Elsewhere names are compared by sound.
- "Possible match" quotes the notice, so that it can be judged.
- Answers are cached for 5 minutes.

## Street data

`georgia_outages/streets.json`: © OpenStreetMap contributors, [ODbL 1.0](https://www.openstreetmap.org/copyright), compiled by [gatishva-bot](https://github.com/dispbd/gatishva-bot).
