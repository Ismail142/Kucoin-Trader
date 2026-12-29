# KuCoin Trader

A Python command-line tool for placing individual and bulk spot market orders on KuCoin. Buy multiple cryptocurrencies with an equal allocation of USDT, or sell holdings individually or in proportion to their current portfolio weights.

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)
![Exchange](https://img.shields.io/badge/Exchange-KuCoin-23AF91)
![Trading](https://img.shields.io/badge/Trading-Spot%20%7C%20Market-2563EB)

> [!WARNING]
> Live mode places real market orders using your KuCoin account. Start with test mode, review every order plan, and verify the results in KuCoin. This is an independent project, not an official KuCoin product.

## Contents

- [Features](#features)
- [Getting started](#getting-started)
- [Usage](#usage)
- [Trading examples](#trading-examples)
- [Order logging and error handling](#order-logging-and-error-handling)
- [Project structure](#project-structure)
- [Troubleshooting](#troubleshooting)
- [Limitations](#limitations)
- [Contributing](#contributing)

## Features

| Feature | Description |
| --- | --- |
| Bulk buying | Distribute a total USDT amount equally among the coins in `Crypto.xlsx`. |
| Selected buying | Enter a comma-separated list of symbols and buy equal amounts of each. |
| Proportional selling | Distribute a total sale across eligible holdings according to their USDT market values. |
| Selected selling | Sell the same USDT value of each selected coin, or all available units of each. |
| Test mode | Submit order requests to KuCoin's test-order endpoint without executing trades. |
| Live mode | Submit real spot market orders after confirmation. |
| Pre-trade checks | Validate trading pairs, available balances, minimum order amounts and quantity increments. |
| Stablecoin protection | Exclude predefined stablecoins from sale plans and sellable portfolio weights. |
| Error handling | Check clock synchronization, handle rate limits and investigate ambiguous order responses. |
| Order logging | Record client order IDs locally before live submissions. |

This tool is interactive: it does not trade on a schedule, generate trading signals, use leverage or automatically rebalance a portfolio.

## Getting started

### 1. Prerequisites

- Python 3.9 or newer (Python 3.11 is a suggested starting point).
- A KuCoin account with access to the classic spot Trading account.
- A KuCoin API key, secret and API passphrase.
- An internet connection.
- Git (optional if downloading the repository as a ZIP).

The script is written in Python. Node.js and npm are not required.

### 2. Download the project

```bash
git clone https://github.com/Ismail142/Kucoin-Trader.git
cd Kucoin-Trader
```

Alternatively, use **Code → Download ZIP** on the [GitHub repository](https://github.com/Ismail142/Kucoin-Trader), extract the archive and open a terminal in the extracted project folder.

### 3. Create a virtual environment

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

If PowerShell blocks activation, use the environment's Python executable directly (e.g. `.\.venv\Scripts\python.exe`) in the commands below.

### 4. Install the dependencies

```bash
python -m pip install --upgrade pip
python -m pip install kucoin-universal-sdk requests pandas python-dotenv openpyxl
```

| Package | Purpose |
| --- | --- |
| `kucoin-universal-sdk` | Official KuCoin API client |
| `requests` | Public market data and server time requests |
| `pandas` | Read the cryptocurrency workbook |
| `python-dotenv` | Load environment variables |
| `openpyxl` | Read Excel (.xlsx) files |

Dependency versions are not currently pinned in this repository. If an SDK update introduces an incompatibility, check the [official SDK releases](https://github.com/Kucoin/kucoin-universal-sdk/releases).

### 5. Configure your KuCoin API credentials

1. Sign in to KuCoin and open API Management.
2. Create a dedicated API key for this tool.
3. Enable **General** (account and order information) and **Spot** (order placement) permissions. No withdrawal, margin or futures permission is needed.
4. Configure an IP restriction where supported. Save the key, secret and API passphrase securely.

See the [official KuCoin API documentation](https://www.kucoin.com/docs-new) for current permissions and account requirements.

Copy the example environment file:

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**

```bash
cp .env.example .env
```

Open `.env` in a text editor and enter your credentials:

```dotenv
API_KEY="your_api_key"
SECRET="your_api_secret"
PASSPHRASE="your_api_passphrase"
```

> [!IMPORTANT]
> Never publish your real credentials or share your `.env` file. The repository ignores `.env`, but you should still check staged changes before committing. Review `order_ids.csv` before publishing it too, since it may reveal details of your trading activity. Revoke and replace any exposed API credentials.

### 6. Prepare your coins and account

For bulk buys, open `Crypto.xlsx` and edit its cryptocurrency list. Keep the column header exactly as `Symbol`. Use one ticker per row, without a `-USDT` suffix.

For example:

| Symbol | Name |
| --- | --- |
| BTC | Bitcoin |
| ETH | Ethereum |
| SOL | Solana |

The other columns are optional for trading; only `Symbol` is read. Blank entries are ignored, and duplicate tickers or unavailable pairs block a bulk buy.

For live buying, make sure the KuCoin **Trading** account has enough available USDT. For selling, the relevant coins must be available in that same account. Balances in other account types are not included by this script.

### 7. Run the application

From the project directory, run:

```bash
python index.py
```

If you already use npm, the repository also supports `npm start`, which runs the same Python script.

## Usage

The application first checks the difference between the local clock and KuCoin's server time. It then guides you through these choices:

| Prompt | Option | Action |
| --- | --- | --- |
| Trade direction | `b` / `s` | Buy / Sell |
| Execution mode | `t` / `l` | Test / Live |
| Confirm mode | `y` / `n` | Confirm or choose again |
| Trading scope | `a` / `c` | All eligible coins / Specific coins |
| Amount | Number or `all` (selling only) | Enter the requested trade amount |
| Final confirmation | `y` / `n` | Submit the plan or review the amount again |

All dollar amounts in the prompts represent USDT, rather than fiat USD deposits or withdrawals.

### Execution modes

| Test mode | Live mode |
| --- | --- |
| Uses the test-order endpoint. | Uses the real order endpoint. |
| Does not execute trades. | Can change your account balances. |
| Still uses real API credentials and reads account/market data. | Requires sufficient available assets. |
| Low USDT balance does not block pre-buy checks. | Low USDT balance blocks pre-buy checks. |
| Does not record live client order IDs. | Records client order IDs before order submission. |

Test mode is not a paper-trading simulator and does not predict actual fills, fees or future results. See [KuCoin's test-order documentation](https://www.kucoin.com/docs-new/rest/spot-trading/orders/add-order-test).

## Trading examples

The examples below use hypothetical balances and amounts. They illustrate the calculations, not recommended investments.

### 1. Buy all coins from Excel

- Choose `b` → `t` → `y` → `a`.
- Confirm that the workbook is updated.
- Enter a total amount and review the equal allocation.

If your workbook contains five coins and the total is 100 USDT:

```text
100 USDT / 5 coins = 20 USDT per coin
```

If the result has more than two decimal places, each share is rounded down. Any remainder from this calculation stays unallocated.

For example, 100 USDT split across three coins results in three orders of 33.33 USDT and 0.01 USDT left unallocated.

### 2. Buy selected coins

- Choose `b` → `t` → `y` → `c`.
- Enter symbols such as `BTC,ETH,SOL`.
- Enter a total of 60 USDT.
- Review the plan: 20 USDT allocated to each coin.

### 3. Sell proportionally across your holdings

- Choose `s` → `t` → `y` → `a`.
- Enter the total amount of USDT value you plan to sell.

The script values each available, eligible holding using its last traded USDT price:

```text
Holding value = Available quantity × Last price
Portfolio weight = Holding value / Total eligible portfolio value
Planned sale = Requested total × Portfolio weight
```

For an illustrative 200 USDT sale:

| Coin | Holding value | Weight | Planned sale |
| --- | ---: | ---: | ---: |
| BTC | 500 USDT | 50% | 100 USDT |
| ETH | 300 USDT | 30% | 60 USDT |
| SOL | 200 USDT | 20% | 40 USDT |
| **Total** | **1,000 USDT** | **100%** | **200 USDT** |

The tool converts the planned sale into coin quantities, rounding each down to its permitted trading increment. Orders below exchange minimums are skipped, not redistributed among the other holdings.

Enter `all` to plan the sale of every eligible holding. This includes eligible coins not listed in Excel. Small residual balances may remain because of rounding and minimum order rules.

### 4. Sell selected coins

- Choose `s` → `t` → `y` → `c`.
- Enter the symbols, for example `BTC,ETH`.
- Enter the amount to sell **per coin**.

Entering 25 USDT means the intended total is 50 USDT across the two coins, provided both meet balance and minimum order constraints. Entering `all` instead targets the entire available balance of each selected coin.

### Stablecoins

The following symbols are excluded from all sell plans and from portfolio-weight calculations:

`USDT`, `USDC`, `DAI`, `TUSD`, `FDUSD`, `USDD`, `PYUSD`, `USDP`, `BUSD`, `USDE`.

Other coins without an active USDT pair or usable price are also excluded. This list is defined in `index.py`; it is not a comprehensive or automatically maintained classification of stablecoins.

## Order logging and error handling

In live mode, the script appends a record to `order_ids.csv` before each submission. The file currently uses four fields without a header:

```text
timestamp,symbol,direction,client_order_id
```

The line records an attempt, not a confirmed execution. A returned exchange order ID is counted as successful placement; it does not necessarily prove a full fill.

If a response is unclear, the script attempts to query the order by its client ID. A rate-limit rejection can be retried once after a delay. If clock error `400002` occurs, the script stops submitting further orders.

> [!CAUTION]
> If an order is reported as UNKNOWN or a run is interrupted, check KuCoin's order history and the saved client IDs before repeating the operation. Earlier orders may already have executed even if a later order failed. The script does not automatically reconcile previous runs or prevent duplicate trades after a restart.

## Project structure

```text
Kucoin-Trader/
├── index.py         # Trading, validation and order submission logic
├── Crypto.xlsx      # Configurable list for bulk buying
├── order_ids.csv    # Live order attempt log
├── .env.example     # Configuration template
├── .gitignore       # Git exclusions
├── package.json     # Project metadata and optional npm launcher
└── README.md        # Documentation
```

## Troubleshooting

| Problem | What to check |
| --- | --- |
| `ModuleNotFoundError` | Activate the correct virtual environment and install all dependencies. |
| Workbook missing or `Symbol` column error | Run the command from the project folder and ensure `Crypto.xlsx` exists with the correct header. |
| Invalid API credentials or permission error | Review `.env`, API permissions, IP restrictions and the original API passphrase. |
| Insufficient USDT | Check available funds in the Trading account rather than other KuCoin accounts. Allow for trading fees. |
| Coin does not exist or trading is disabled | Confirm the current ticker and that its USDT market is enabled on KuCoin. |
| Order below minimum | Increase the requested amount or adjust the selected coins. Exchange minimums differ by trading pair. |
| Error `400002` | Synchronize the system clock and retry only after checking any prior orders. On Windows, try `w32tm /resync` from an elevated terminal. On Linux or macOS, use your system's automatic time synchronization. |
| Rate limit | Allow the cooldown and inspect the order summary before retrying. |
| UNKNOWN order result | Inspect KuCoin order history and retrieve the relevant client ID from the local log. Do not automatically rerun. |

## Limitations

- Uses spot market orders only; executed prices may differ from displayed prices because of market movement and slippage.
- Sale valuations are estimates before trading fees and quantity rounding.
- Equal buying allocations do not rebalance existing holdings to equal portfolio weights.
- Excludes locked/unavailable balances, other KuCoin account types and holdings without active USDT pairs.
- Orders are submitted sequentially; the batch is not atomic. Some can execute even when others fail.
- Checks do not guarantee execution. Exchange rules, balances and prices can change after planning.
- The project does not currently provide automated tests, pinned dependencies, a dashboard or scheduled trading.

## Contributing

Bug reports and improvements are welcome.

1. Fork the repository.
2. Create a branch for your proposed change.
3. Make your changes and test them without submitting real trades.
4. Open a pull request describing the changes and testing performed.

Report problems in [GitHub Issues](https://github.com/Ismail142/Kucoin-Trader/issues). Do not include API secrets, private account information or unredacted trading logs.

## Resources

- [KuCoin API documentation](https://www.kucoin.com/docs-new)
- [Official KuCoin Universal SDK](https://github.com/Kucoin/kucoin-universal-sdk)
- [Python downloads](https://www.python.org/downloads/)

## License

The repository's `package.json` declares ISC. Consult the repository's license terms before redistribution.

---

This project is a trading utility, not a recommendation to buy or sell any asset. Cryptocurrency trading involves risk, and users are responsible for reviewing and authorizing their orders.
