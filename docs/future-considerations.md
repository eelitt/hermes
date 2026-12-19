# Future considerations

Last updated: 2026-12-19. This note is background. It does not override [product.md](product.md), [architecture.md](architecture.md), or [ui.md](ui.md). Accounts and cloud hosting stay out of the current product until [roadmap.md](roadmap.md) opens that work.

Hermes today runs on one person's computer. This note asks: if we later want to use it from anywhere, what should we build, and why that plan beats the other common options?

## How Hermes works today

You start Hermes on your computer. It opens a page at an address only that computer can reach (`127.0.0.1`). The page talks to the same program that runs the research. Saved watchlists, paused runs, and reports stay in a folder on that computer. Helper programs fetch market data and write files. API keys stay in the environment.

```mermaid
flowchart LR
  you[You at this computer]
  page[Operator page]
  serve["hermes serve"]
  runner[Research runner]
  helpers[Helper programs]
  disk[Data folder on this computer]

  you --> page
  page --> serve
  serve --> runner
  runner --> helpers
  runner --> disk
```

The page is a remote control for that running program. Starting a run, approving a save, watching progress, and downloading a report all need Hermes to be alive. Putting the page on the internet means putting the runner, the data folder, and the helper programs there too.

Today the lock is a secret printed once when Hermes starts. Opening the page copies that secret into the browser. That is enough when only this computer can open the page. It is a weak lock if strangers can reach the page.

## What scaling means here

For Hermes, scaling is mostly about **where it runs** and **who may use it**. Handling thousands of visitors comes later.

```mermaid
flowchart TD
  a[1. Use it on this computer]
  b[2. Reach the same Hermes from another device]
  c[3. Keep it running when the laptop is closed]
  d[4. Require a real login]
  e[5. Put it on a stable web address with HTTPS]
  f[6. Later: more speed, then more copies, then more people]

  a --> b --> c --> d --> e --> f
```

The first hosted version can still be **one owner, one data folder, one research run at a time, one running copy**. The current files and locks already assume that. Changing those limits is a later project.

## The plan we would pick

**Put one copy of Hermes on a computer that stays on. Put a front door in front of it that speaks HTTPS. Let that one Hermes program serve both the page and the run commands. Keep the data folder on a disk that survives restarts. Ask the owner to log in before any run, approval, or download.**

```mermaid
flowchart LR
  you[You, from a browser]
  door[Front door: HTTPS]
  hermes[One Hermes program]
  page[Operator page]
  api[Run commands]
  helpers[Helper programs]
  disk[Data disk]

  you -->|HTTPS| door
  door --> hermes
  hermes --> page
  hermes --> api
  hermes --> helpers
  hermes --> disk
```

The front door owns the public name and the HTTPS certificate. Hermes owns login, the session cookie, approvals, and which files may be read. Local development can keep today's "this computer only" setup until the owner specs change.

A hosting company such as Fly, Render, or Railway can run this plan if it gives Hermes a disk that lasts, one copy of the program, and a process that stays up. The company name matters less than those four properties: disk, one copy, long-lived process, and login.

## Why this plan fits

| Need | How the plan meets it |
| --- | --- |
| Who may start a run or approve a save | The person who logged in. Approval still names the exact pending action |
| Where the page and the commands live | Same website, same program. Login cookies, live updates, and downloads stay together |
| Where API keys live | On the host, in the environment or a secret store. The page files never contain them |
| Where saved work lives | On a disk attached to that host |
| How helper programs run | Hermes starts them on the same machine, as it does today |
| How many copies write the data folder | One copy |
| What happens if it crashes | Restart that one host, and restore from a backup of the disk |

Hermes spends the owner's API money and writes the owner's watchlist. Keeping that power on one machine the owner can back up, restart, and lock is the right size for the first hosted version.

The page cannot do useful work by itself. Every start, approval, live update, and download still needs the running Hermes program. Serving the page and the commands from that same program keeps one website address and one login cookie.

The saved files are ordinary SQLite databases on disk, plus a lock that says "this copy of Hermes owns the folder." Two copies writing the same folder would fight. A second copy waits until the storage design changes.

## Other plans, and why they lose

```mermaid
flowchart TD
  goal[Hosted Hermes for one owner]
  pick[One always-on copy, HTTPS front door, login, lasting disk]
  local[Keep it only on the laptop]
  split[Page on a CDN, commands elsewhere]
  short[Short-lived cloud functions]
  many[Many copies behind a load balancer]
  saas[Many customers on one site]

  goal --> pick
  goal -.-> local
  goal -.-> split
  goal -.-> short
  goal -.-> many
  goal -.-> saas
```

| Other plan | What it would mean | Why the chosen plan is better |
| --- | --- | --- |
| Keep it on the laptop | Today's `uv run hermes serve` | Right for daily development. The laptop is off when you close it, and the startup secret is a local lock |
| Private tunnel | SSH, Tailscale, or WireGuard to the same machine | Fine as a first remote path. It still leaves login, a public HTTPS name, backups, and an always-on host undecided |
| Open it on the home network | Listen on a LAN address | Hermes refuses that today. A shared network still needs login and HTTPS |
| Page on a CDN, commands on a server | Host `web/` apart from Hermes | The page still has to call the live runner for every useful action. Two addresses add cookie and browser-permission work for a small page |
| Short-lived cloud functions | Each click starts a tiny job | A research run lasts minutes, starts helper programs, writes pause files, and streams progress. That needs a program that stays up and a disk |
| Hosted app with a throwaway disk | A platform that forgets files on restart | Watchlists, paused runs, and reports would vanish |
| Many copies at once | A load balancer in front of several Hermes programs | The databases and the folder lock allow one writer |
| Many customers on one site | Accounts, billing, separate watchlists | The product has no such mode. Queues, folders, keys, and billing would all need a new design |
| Move helper programs to other machines first | Talk to tools over HTTP before hosting the page | The first hosted copy can keep starting helpers locally. Remote tools can wait |

## Login

A hosted Hermes needs to know **who** is using it. The startup secret cannot do that job: anyone who can open the page currently receives it, and it stays valid until Hermes restarts.

### The login we would pick

**One owner account inside Hermes, plus a session the server remembers.**

```mermaid
flowchart TD
  open[Open the Hermes website]
  signed{Already logged in?}
  form[Show the login form]
  check[Check the password]
  cookie[Give the browser a session cookie]
  work[Start runs, approve saves, download reports]
  deny[Refuse the request]

  open --> signed
  signed -->|yes| work
  signed -->|no| form
  form --> check
  check -->|password matches| cookie
  cookie --> work
  check -->|wrong password| deny
```

- Store a scrambled password on the host, outside the data folder and outside the page files.
- Add a login screen. The page itself may load. Run commands wait for a valid session.
- The session cookie is hidden from page scripts, sent only over HTTPS, and kept to this website.
- Logout and "log in again" cancel the old session on the server.
- Slow down repeated wrong passwords.
- An approval still has to match the signed-in session and the exact pending action.
- Stop printing a startup secret, and stop handing that secret to every visitor who opens the page.
- The local Vite helper stays on this computer. The hosted site uses the public address only.

One account is enough while Hermes has one owner. Extra roles wait until a second person is in scope.

HTTPS is required so the cookie cannot be read on the way. The website name checks move from `127.0.0.1` to that public name. The front door may talk plain HTTP to Hermes on a private connection. The browser still sees HTTPS only.

### Other login ideas

| Other idea | Why it is a weaker first hosted login |
| --- | --- |
| Keep the startup secret | Anyone who opens the page gets it. A leak lasts until restart |
| Password prompt from the front door only | Easy to add. Logout is awkward, and Hermes still trusts whoever reached it |
| Let the front door handle identity | Useful as an extra lock. Hermes would still be open if someone reached it around the front door, and approvals would be tied to a system outside Hermes |
| Sign in with Google or GitHub | Strong if the owner already wants that. It adds extra setup and depends on that outside service being up |
| Passkeys | Strong for one person. More browser and recovery work than a password for the first hosted login |
| Many user accounts | Needed only after a second operator is in scope |

Google login or passkeys can replace the password later. The rule stays the same: run commands trust a Hermes session, and approval stays tied to that session.

## Page and server together

Build the page, then let `hermes serve` hand out those files and answer run commands on the same website. That is the same pairing Phase 7 already uses.

```mermaid
flowchart TB
  subgraph site[One website]
    page[Built operator page]
    api[Run commands]
  end

  browser[Browser] --> site
  site --> hermes[hermes serve]
  hermes --> disk[Data disk]
```

| Piece | Hosted rule |
| --- | --- |
| Page | Built React files. No API keys inside them |
| Server | `hermes serve`: the page, the run commands, the research runner, and the helper programs |
| Website | One public name for the page, the commands, the cookie, live updates, and downloads |
| HTTPS | The front door (Caddy, nginx, or the host's own edge) |
| Where Hermes listens | This computer only, or a private address behind the front door. The front door is what the internet sees |
| Data | A disk for the data folder. The front door and the page files never publish that folder |
| Health | The process is up, the folder lock is held, and the disk can be written |

The Vite development server stays a local tool. The hosted site uses the built files.

## Data, keys, and outside services

- One owner per data folder, until a multi-person design exists.
- Back up the watchlist database, the pause database, traces, reports, and logs. Practice restoring them onto a spare host.
- Keep `.env` and API keys off the built image, off the page files, and off the log. Hermes already must not publish the data folder as website files.
- The host needs outbound internet for Grok and market data. Optional SEC and GitHub helpers need their own settings and, for SEC, Node's `npx`.
- Size the machine for one Python runner plus helper programs. Each live run still costs Grok calls.
- Set a CoinGecko key on a hosted copy. The free CoinGecko pool is for demos.
- Prefer a Tavily key on a hosted copy so search does not lean on the keyless fallback.
- Leave "save without asking" off by default on a remote host. A remote approval still writes the watchlist.
- Restart Hermes with a supervisor. On startup, recover paused runs the way the architecture already requires.
- Keep traces and reports private. They can contain the research goal and market snippets.

SQLite stays the store on this first hosted copy. One writer and a local disk match today's files. Postgres becomes interesting when a second copy, or a second writer, is a real need.

## Later growth

Do this only after the one-owner hosted copy is specified and running.

```mermaid
flowchart LR
  host[One-owner hosted Hermes]
  overlap[More than one run at a time]
  paid[Paid market and search keys]
  remote[Helper programs on other machines]
  copies[A second Hermes copy]
  people[A second person]

  host --> overlap --> paid --> remote --> copies --> people
```

| Step | What changes | What stays |
| --- | --- | --- |
| Overlapping runs | Confirm the shared tool connection can handle it, then allow more than one live run | One data folder, one copy |
| Paid data | CoinGecko key, Tavily, and a sturdier stock feed if Yahoo is too fragile | The same tool contracts |
| Remote helpers | Talk to tool programs over HTTP when they leave the host | The same allowlists: which tools may read, which may write |
| Second copy | Replace SQLite and the folder lock with shared storage and a shared lock | One owner, same approval rules |
| Second person | Accounts, separate data, and an approval policy | Saves still go through the local storage helper |

A public product for many customers is a new product. It needs separate data, separate keys or billed shared keys, and a queue that cannot mix watchlists. That work starts from a roadmap decision, with `product.md` rewritten first.

## Specs that would have to change

A hosted login and a public website would need updates in at least:

- [product.md](product.md): accounts and cloud hosting are currently out of scope.
- [architecture.md](architecture.md): where Hermes listens, the folder lock, the front door, and the process model.
- [ui.md](ui.md): login, session cookie, website-name checks, and dropping the startup secret.
- [conventions.md](conventions.md): `hermes serve` listen rules and any new settings.
- [tech-stack.md](tech-stack.md): a decision-log row for the host, front door, and session store.

Until those specs change, the supported setup is `uv run hermes serve` on the owner's computer, with the page opened at the printed local address.
