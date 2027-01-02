[한국어](README.md) · English

# A4A API MCP — connect your AI to Korean listed-company financials and filings

Ask an AI such as Claude "What was Samsung Electronics' revenue as known on 2019-05-01?" and it fetches the value **that was actually knowable on that date** from A4A API. No code to write and nothing to install.

A4A API is point-in-time data on financial statements and regulatory filings for companies listed on KOSPI and KOSDAQ. Delisted companies are kept, so it fits backtesting, factor research and filing analysis.

- Overview and free sign-up: https://a4a.kr
- Python examples: https://github.com/spctarm07/a4a-examples

## The easy way: connect without installing anything

You do not need a key. Sign in with your email when you connect. If you are new, a free account is created at that point.

**Claude** — add [A4A Korean Stocks](https://claude.ai/directory/connectors/a4a-korean-stocks) from the connector directory.

**Claude Code** — run this line, then open `/mcp` inside Claude Code to sign in.

```bash
claude mcp add --transport http a4a https://a4a.kr/mcp
```

**Cursor** — put this in `~/.cursor/mcp.json`.

```json
{
  "mcpServers": {
    "a4a": { "url": "https://a4a.kr/mcp" }
  }
}
```

For other AI tools that accept a remote MCP address, try `https://a4a.kr/mcp`. Mention A4A in your first question, as in "Analyze Samsung Electronics with A4A". Charts that open beside the chat start with the Plus plan, and a free 7-day trial lets you try them first. The sign-in page is in Korean.

## Run it on your own computer: 3 steps

Use this if you want large results saved as CSV files or prefer to manage the key yourself.

### 1. Get a free key

Enter your email at https://a4a.kr/contact. Press the button in the confirmation mail and the key appears on screen. No card details are asked. The site is in Korean.

### 2. Connect it to your AI

You need `uv`. If you do not have it, run the one-line installer at https://docs.astral.sh/uv/ first.

**Claude Code** — one line in the terminal

```bash
claude mcp add krpit --env KRPIT_API_KEY=your-key -- uvx --from https://api.a4a.kr/downloads/krpit_mcp-0.1.9-py3-none-any.whl krpit-mcp
```

**Claude Desktop** — open `claude_desktop_config.json` from Settings → Developer → Edit Config, add the block below and restart the app.

```json
{
  "mcpServers": {
    "krpit": {
      "command": "uvx",
      "args": ["--from", "https://api.a4a.kr/downloads/krpit_mcp-0.1.9-py3-none-any.whl", "krpit-mcp"],
      "env": { "KRPIT_API_KEY": "your-key" }
    }
  }
}
```

**Cursor** — put the same block in `~/.cursor/mcp.json`. Other AI tools that use the `mcpServers` format work the same way.

### 3. Ask in plain words

```text
Find the company that used to be called Daewoo Shipbuilding & Marine Engineering. Search by its Korean name 대우조선해양.
```

```text
Show Samsung Electronics' trailing four-quarter revenue and operating profit as known on 2019-05-01.
```

```text
Show how Hanwha Ocean's 2015 net income differed before and after the restatement.
```

```text
Summarize the filings Samsung Electronics made in 2024 by type.
```

```text
Tell me what my plan lets me see.
```

Company names in the data are Korean. Stock codes such as 005930 always work.

## What you can ask for

| Data | Contents |
|---|---|
| Point-in-time financials | 24 standard accounts plus 10 more such as inventories, trade receivables, PP&E and SG&A, single-quarter values, trailing four quarters, ROE, debt ratio, factors. From 2011 |
| Listed companies on a date | Delisted and merged companies are included for the period they were listed |
| Filing events | Preliminary earnings, contracts, dividends, rights offerings, convertible bonds, buybacks and more, 90 types. From 2011 |
| Event amounts and terms | Amount, price and dilution for convertible bonds, offerings and buybacks |
| Other tables | Preliminary earnings figures, dividends, share counts, book value per share, insider and 5% holdings, supply contracts, refixings, company name history |
| Where profit moved | How much of a profit change came from sales and from each cost |
| Sales by product, utilization, order backlog | What was sold, how busy the plants were, work still to deliver |
| Financial companies | Capital ratios of banks, brokers and insurers; credit costs, delinquency and NPL ratios of banks and card companies; net interest margin of banks. Since 2015 |
| Company guidance | Targets the company filed and what it actually reported |
| Annual report tables | Headcount and average pay, largest shareholders, audit opinions, R&D spending, use of raised funds, stakes in other companies. From fiscal 2011 |
| New filings | The time a filing first appeared, with key figures |
| Changes only | Rows added or changed since your last fetch |

There are no prices, volumes, market caps, fund flows or news. When you ask for these, the AI is told to answer first with A4A data, then look up the rest on the web and list it separately under its own heading with a source for every line. Web search is a feature of your AI app, and A4A does not verify outside data.

## What the free plan covers

- The latest 5 core accounts for every listed company
- Full history, past-date queries and filings for 50 sample companies
- The same full access for 20 companies of your choice
- The complete list of companies listed on any past date, plus one year of classified filings, preliminary earnings and dividends for every company. Values from the last 12 weeks are hidden
- One 7-day trial of the Plus plan

When something is left out because of your plan, the AI tells you what was left out. Plans are compared at https://a4a.kr/pricing.

## 16 tools

The AI picks the right one, so there is nothing to memorize.

| Tool | What it does |
|---|---|
| `find_company` | Find a company by name or stock code. Former names work too |
| `get_fundamentals` | Financials as known on a date |
| `screen_companies` | Find companies by conditions, such as three straight years of losses, or rank an industry by margin |
| `get_universe` | Companies listed on a date |
| `get_events` | Filing events |
| `get_table` | Restated figures, preliminary earnings, dividends, holdings, supply contracts and what became of them, risk filings, refixings, share counts, book value per share and more |
| `get_new_filings` | New filings |
| `get_changes` | Only what changed since last time |
| `my_companies` | View your 20 chosen companies on the free plan and Plus |
| `set_my_companies` | Change your chosen companies |
| `list_codes` | Names of financial items and event types |
| `my_plan` | Your plan scope and today's usage |
| `trial_status` | See whether the 7-day Plus trial is available and when it ends |
| `plus_trial` | Start or end the 7-day Plus trial. Just ask the AI to start it |
| `beyond_a4a` | For things A4A does not have, such as prices, news and analyst forecasts: where to look and how to cite it |
| `krpit_guide` | The full guide for AI agents |

For large results, ask the AI to save a CSV file. The full result goes to the file and only a summary stays in the chat.

## Your key stays on your computer

This program runs on your computer and the key lives only in your local settings. Data is fetched from `https://api.a4a.kr` with your key. Nothing is sent anywhere else.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `KRPIT_API_KEY 환경변수가 비어 있습니다` | The key is missing. Check the `env` part of your connection settings |
| Claude Desktop cannot find `uvx` | Run `which uvx` in a terminal and put the full path in `command` |
| `[invalid_key]` | Copy the key again. Signing up again with the same email issues a new key |
| `[plan_upgrade]` | The data is outside your plan. Read the notice the AI relays |
| Connected but no tools appear | Quit the AI app completely and open it again |

Tool descriptions and messages are written in Korean. AI agents read them without trouble and answer in your language.

## Use the latest code

The install address above is pinned to a version. To run the latest code in this repository, use the repository address instead.

```bash
claude mcp add krpit --env KRPIT_API_KEY=your-key -- uvx --from git+https://github.com/spctarm07/a4a-mcp krpit-mcp
```

## About the name

The service is called A4A API. The program name `krpit-mcp` and the key prefix `krpit_` refer to the same service.

## License

MIT, for the code in this repository. Use of the data follows https://a4a.kr/terms.
