# Stack rationale

Last updated: 2026-12-19. These are design choices. Implementation has not started. See [Tech stack](tech-stack.md) for versions and the decision log.

Imagine asking Hermes: “Compare Bitcoin and Ethereum and save the ones worth watching.”

Grok can explain why one looks more promising. But you should be able to see where the prices came from, reject a proposed save, and pick up later without repeating a completed save. That is why **Grok writes the analysis, Python enforces the rules, and SQLite remembers what happened.**

Hermes is for one person on one computer. The watchlist and run history stay local. Live research still needs the internet and a paid xAI account.

## Why Python 3.12?

Python lets us use `yfinance` for stock data, LangGraph for pausing and resuming work, and LangChain's MCP connector for tools in the same project. Picking one Python version gives us one setup to test on Windows.

**TypeScript** with LangGraph.js and the TypeScript MCP toolkit would let us share a language with the future web page. We would need a different stock library or a separate Python program for `yfinance`. The research tools matter from the start. The web page comes in Phase 7.

## Why four steps in LangGraph?

We define the workflow ourselves with LangGraph's `StateGraph`. The planner lists what to look up, the researcher gathers evidence, the analyst weighs it, and the actor handles proposed saves. Python decides which step runs next.

The payoff comes when you pause. Suppose you approve a watchlist entry but close the terminal before approving the Markdown export. LangGraph saves the run's place. On resume, the actor skips the completed entry and asks about the export.

A plain Python script would be shorter for a one-time report, but we would have to build pause and resume ourselves. A ready-made agent (`create_agent`) would save code too, but make it harder to test each role separately. Asking another model to choose the next step would cost a call for a decision Python can already make.

### Why Python handles the figures

Letting Grok write the whole report would be simpler. It would also give the model a chance to change a price while copying it. Instead, Python takes snapshot figures from tool results and builds the Markdown report. Grok supplies the explanation. The goal and search results stay separate from the model's fixed instructions.

Python tracks each lookup by step, tool and requested asset. A Bitcoin quote cannot fill an Ethereum gap. Missing calls get `not_called`. The default allows eight reads and eight researcher model turns separately. Two stocks can take six market reads, one watchlist page and one exact lookup. Talking to Grok should not spend those reads or prevent export.

These checks have limits. A quote could be for the wrong coin. Hermes keeps the identity the tool returned but does not check it against the request. It also does not verify numbers in Grok's prose, and a search snippet can influence the saved recommendation. See [Graph](graph.md).

## Why xAI Grok?

The owner chose Grok. We did not run a contest between Grok, OpenAI, Anthropic, and Gemini. Supporting one provider means we only need to test one way of calling tools and returning answers in the required format. `langchain-xai` connects Grok to the workflow.

**Ollama** could run a model locally without paying for each API call. It would also require local model setup and a second set of tests. Hermes uses xAI only, so a live run costs money and sends requests to xAI.

You set `XAI_API_KEY` and `HERMES_LLM_MODEL` in `.env` so you can choose a model your account can use. Setup does not call xAI to verify the ID. `HERMES_LLM_REASONING_EFFORT` starts at `medium`, a starting point between less and more reasoning, not a measured optimum.

Grok's built-in web search stays off. Using the same search tool for every run lets you see the call in the run history.

## Why MCP and two tool servers?

Direct Python calls would be simpler for our own tools. **MCP** (Model Context Protocol) gives our tools and third-party tools the same way to talk to Hermes. The cost is starting and managing separate programs.

We split our tools by what they can change:

- **`market`** searches the web and reads crypto and stock data. It cannot save a watchlist entry.
- **`local`** reads the watchlist and handles all saves. It chooses export filenames under the data folder. A general file tool would give the model more access than it needs.

Python builds the save list from checked candidates and separate requests to watch an asset or save a note. Each approval names one exact action unless auto-approval is enabled. Clicking twice on Bitcoin must not approve Ethereum.

**FastMCP** turns Python functions into tools without making us write the message handling ourselves. One **`MCPAdapter`** connects to both servers, plus SEC EDGAR and read-only GitHub when configured. It already handles several servers, so a proxy would add another program to maintain. Hermes filters the combined list by name so the researcher never sees GitHub write tools.

The programs exchange messages over **stdio** (standard input and output). HTTP would make sense for remote tools. Here it would mean managing local network ports. Phase 4 still needs to confirm that `uv run` starts the servers reliably on Windows.

We use `fastmcp` and `langchain.mcp` because the older `mcp.server.fastmcp` and `langchain-mcp-adapters` entry points are retired. The new connector is still in beta, so we will lock its version after the first passing integration test.

## Why these data sources?

- **Crypto: CoinGecko's public API.** We can ask for a few specific things, such as a price or coin profile, without signing up. Its hosted MCP server offers over 70 tools we would have to filter. Keyless access is for demos: about five calls a minute per IP. A `429` response means `rate_limited`. A CoinGecko key is optional.
- **Stocks: Yahoo Finance through `yfinance`.** It covers the quotes and profiles we need without a paid data plan. A commercial feed would make more sense if we needed guaranteed availability. Keeping `yfinance` inside the stock tools means we can replace it without changing the analyst.
- **Search: Tavily with a key, DuckDuckGo through `ddgs` otherwise.** Requiring a service like Serper would add another signup before the first search. The result names the provider. We get short snippets, so the analyst may miss context from the full article.

## Why two SQLite files?

SQLite gives us a database without a database server. The two files answer different questions:

- **`data/checkpoints.db` — Where did I stop?** LangGraph's `AsyncSqliteSaver` stores the state needed to resume. We turn on strict loading with `LANGGRAPH_STRICT_MSGPACK=true` to restrict what the loader can reconstruct.
- **`data/hermes.db` — What did I save?** Python's built-in `sqlite3` handles the watchlist, notes, run records and write receipts. The small schema needs little SQL, so a library that maps rows to Python objects (an ORM) would add little.

Suppose a save succeeds but the reply never arrives. The local server saves the result alongside the change in one transaction. Repeating the request with the same ID retrieves that result, even if you have since edited the entry. A confirmed refusal needs no retry. An export can use the file itself as proof: accept identical content, never replace different content.

The first watchlist page only shows the latest entries. Hermes checks missing tickers together before saying they are absent. If two coins share a ticker, it reports the conflict instead of replacing the first coin.

One file would be simpler to copy, but replacing a damaged checkpoint file should not mean replacing the watchlist. Postgres or Supabase would be worth considering for many people updating shared data. A vector database helps find old notes by meaning. Looking up a saved ticker needs neither.

## Why a command line before a web page?

The command line lets us test a complete run, including approval and resume, before building a website. **Typer** uses Python function arguments to define commands and generate help. Built-in `argparse` would save a dependency but require separate argument definitions. The planned commands are `run`, `resume`, `watchlist`, `trace`, and `eval`.

After the command-line demo, [Phase 7](ui.md) adds a local page for watching runs and approving saves. **React** updates the run cards and approval controls as events arrive. **TypeScript** checks the data the page expects, and **Vite** builds the page. Streamlit would be quicker for a simple dashboard, but we want the page to follow a running Python job even as the user switches views.

**Starlette** defines the local routes and **uvicorn** serves them. FastAPI's automatic API documentation would be useful for many outside clients. We have one local page using the same run code as the command line. It can show several runs, but only one executes at a time until we know the MCP client can handle overlapping runs.

## How do we know a run worked?

If a report sounds convincing but the required price lookup failed, the run should fail its check. We can answer that question from the tool record without asking another model for an opinion.

**Unit tests** use a scripted model and simulated network replies. They can reproduce a timeout or rejected save without an API key. **`hermes eval`** is a separate live check. It costs one Grok run per sample task. It checks completion, required lookups, exact saved assets, scope, unwanted writes and export headings. Saving Bitcoin alone fails a request to save both coins.

The [evaluation](evaluation.md) also reports whether snapshot figures appear in successful tool results. That metric does not decide the exit code. Passing the checks says nothing about whether the investment argument is persuasive. A judge model could comment on the writing, but would add cost and could disagree between runs. Local traces let us inspect what happened without requiring a LangSmith account.

## Why these development tools?

- **uv** installs packages, locks versions, and runs commands. Poetry could do the same job. Using uv gives everyone one set of setup instructions and one `uv.lock` file.
- **Pydantic and pydantic-settings** check tool inputs, model replies, and settings when they arrive. Plain Python data classes would need extra checks for values coming from outside the program.
- **httpx** lets the workflow wait for web replies without blocking other work. `requests` would be simpler in a program that only does one thing at a time.
- **Ruff and Pyright** cover formatting, common mistakes, and type errors. Ruff combines jobs that would otherwise take Black and Flake8. Pyright starts in basic mode; mypy is a viable alternative.
- **pytest and pytest-asyncio** let us reuse test setups and test steps that wait for tools. Built-in `unittest` can do both, but needs more setup for the same cases.
