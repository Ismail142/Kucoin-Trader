import os
import time
import uuid
import requests
import pandas as pd
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from dotenv import load_dotenv

from kucoin_universal_sdk.api import DefaultClient
from kucoin_universal_sdk.model import (
    ClientOptionBuilder,
    TransportOptionBuilder,
    RestError,
)
from kucoin_universal_sdk.generate.spot.order import (
    AddOrderReqBuilder,
    AddOrderReq,
    GetOrderByClientOidReqBuilder,
)
from kucoin_universal_sdk.generate.account.account import (
    GetSpotAccountListReqBuilder,
    GetSpotAccountListReq,
)

load_dotenv()

# Stablecoins are never sold and don't count toward portfolio weights
STABLECOINS = {"USDT", "USDC", "DAI", "TUSD", "FDUSD", "USDD", "PYUSD", "USDP", "BUSD", "USDE"}

# ---------------------------------------------------------------------------
# FIX 1: Clock sync check — run before anything else
# ---------------------------------------------------------------------------
def check_time_sync():
    try:
        resp = requests.get("https://api.kucoin.com/api/v1/timestamp", timeout=5)
        server_ms = resp.json()["data"]
        local_ms = int(time.time() * 1000)
        drift = abs(server_ms - local_ms)
        if drift > 4000:
            print(f"⚠️  Clock drift detected: {drift}ms")
            print("    Fix: Run  'w32tm /resync'  (Windows)  or  'sudo ntpdate -u pool.ntp.org'  (Linux/Mac)")
            print("    Exiting — sync your clock then re-run the script.\n")
            exit(1)
        else:
            print(f"✅ Clock in sync (drift: {drift}ms)\n")
    except Exception as e:
        print(f"⚠️  Could not verify time sync with KuCoin: {e}")
        print("    Proceeding anyway — if you get error 400002, sync your system clock.\n")

check_time_sync()

# ---------------------------------------------------------------------------
# Client setup
# ---------------------------------------------------------------------------
API_ENDPOINT = "https://api.kucoin.com"

http_transport_option = (
    TransportOptionBuilder()
    .set_keep_alive(True)
    .set_max_pool_size(10)
    .set_max_connection_per_pool(10)
    .build()
)

client_option = (
    ClientOptionBuilder()
    .set_key(os.getenv("API_KEY", ""))
    .set_secret(os.getenv("SECRET", ""))
    .set_passphrase(os.getenv("PASSPHRASE", ""))
    .set_spot_endpoint(API_ENDPOINT)
    .set_transport_option(http_transport_option)
    .build()
)

client = DefaultClient(client_option)
order_api = client.rest_service().get_spot_service().get_order_api()
market_api = client.rest_service().get_spot_service().get_market_api()
account_api = client.rest_service().get_account_service().get_account_api()


# Every live order ID is written here before the order is sent
ORDER_LOG = "order_ids.csv"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def round_down_to_increment(size: Decimal, increment: str) -> Decimal:
    """Round size DOWN to a valid multiple of the symbol's baseIncrement."""
    inc = Decimal(increment)
    if inc == 0:
        return size
    return (size / inc).to_integral_value(rounding=ROUND_DOWN) * inc


def get_public_data(path: str):
    """Fetch a public KuCoin endpoint directly and return its 'data' field."""
    resp = requests.get(API_ENDPOINT + path, timeout=15)
    resp.raise_for_status()
    body = resp.json()
    if body.get("code") != "200000" or not body.get("data"):
        raise ValueError(f"KuCoin returned no data for {path}: {body.get('code')} {body.get('msg', '')}")
    return body["data"]


def get_trade_accounts():
    """Balances in the spot Trading account."""
    req = (
        GetSpotAccountListReqBuilder()
        .set_type(GetSpotAccountListReq.TypeEnum.TRADE)
        .build()
    )
    accounts = account_api.get_spot_account_list(req).data
    if accounts is None:
        raise ValueError("KuCoin account list came back empty or could not be read")
    return accounts


def check_buy(coins, amount: Decimal, symbols: dict, usdt: Decimal):
    """
    Run every pre-buy check and return (file_problems, amount_problems).
    File problems need Crypto.xlsx fixed. Amount problems can be fixed by changing the total.
    """
    file_problems, amount_problems = [], []

    duplicates = sorted({c for c in coins if coins.count(c) > 1})
    if duplicates:
        file_problems.append(f"Listed more than once: {', '.join(duplicates)}")

    for coin in dict.fromkeys(coins):
        info = symbols.get(f"{coin}-USDT")
        if info is None:
            file_problems.append(f"{coin}-USDT does not exist on KuCoin")
            continue
        if not info["enableTrading"]:
            file_problems.append(f"{coin}-USDT has trading disabled")
            continue
        minimum = max(Decimal(info.get("minFunds") or "0"), Decimal(info.get("quoteMinSize") or "0"))
        if amount < minimum:
            amount_problems.append(f"{coin}-USDT needs at least ${minimum} (your share is ${amount})")

    needed = amount * len(coins)
    if usdt < needed:
        message = (
            f"Not enough USDT: order amount is ${needed:.2f}, "
            f"available ${usdt.quantize(Decimal('0.01'), rounding=ROUND_DOWN)}"
        )
        if mode == "live":
            amount_problems.append(message)
        else:
            # Test orders spend nothing, so a low balance shouldn't block them
            print(f"⚠️  {message} (ignored in test mode)")

    return file_problems, amount_problems


def get_portfolio():
    """
    Read Trading account holdings from KuCoin and value them in USDT.
    Returns (holdings, ignored): sellable coins, and coins with no active USDT pair.
    """
    accounts = get_trade_accounts()

    symbols = {s["symbol"]: s for s in get_public_data("/api/v2/symbols")}
    prices = {t["symbol"]: t["last"] for t in get_public_data("/api/v1/market/allTickers")["ticker"]}

    holdings, ignored = [], []
    for account in accounts:
        coin = account.currency
        available = Decimal(account.available or "0")
        if available <= 0 or coin in STABLECOINS:
            continue

        symbol = f"{coin}-USDT"
        info = symbols.get(symbol)
        price = Decimal(prices.get(symbol) or "0")
        if info is None or not info["enableTrading"] or price <= 0:
            ignored.append(coin)
            continue

        holdings.append({
            "symbol": symbol,
            "available": available,
            "price": price,
            "value": available * price,
            "info": info,
        })

    holdings.sort(key=lambda h: h["value"], reverse=True)
    return holdings, ignored


def plan_sells(holdings, total: Decimal):
    """Split `total` USD across holdings according to each coin's portfolio weight."""
    portfolio_value = sum(h["value"] for h in holdings)
    orders, skipped = [], []

    for h in holdings:
        weight = h["value"] / portfolio_value
        usd = total * weight
        # Multiply before dividing to keep precision; never exceed the balance
        if total >= portfolio_value:
            raw_size = h["available"]  # selling everything
        else:
            raw_size = min(h["available"], h["available"] * total / portfolio_value)
        size = round_down_to_increment(raw_size, h["info"]["baseIncrement"])

        min_size = Decimal(h["info"].get("baseMinSize") or "0")
        min_funds = Decimal(h["info"].get("minFunds") or "0")

        row = {"symbol": h["symbol"], "weight": weight, "usd": usd,
               "size": format(size.normalize(), "f")}

        if size <= 0 or size < min_size or size * h["price"] < min_funds:
            skipped.append(row)
        else:
            orders.append(row)

    return orders, skipped


def ask_total(prompt: str):
    """Ask for a positive USD amount, cut off at 2 decimal places (never rounded up)."""
    while True:
        try:
            total = Decimal(input(prompt).strip()).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        except InvalidOperation:
            print("Invalid input. Please enter a valid number.")
            continue
        if total.is_finite() and total > 0:
            return total
        print("The amount must be greater than zero.")


# ---------------------------------------------------------------------------
# Prompt for buy or sell mode
# ---------------------------------------------------------------------------
while True:
    tradeDirection = input("Enter 'b' to BUY 🟢 or 's' to SELL 🔴 : ").strip().lower()
    if tradeDirection in ["b", "s"]:
        tradeDirection = "buy" if tradeDirection == "b" else "sell"
        break
    else:
        print("Invalid input. Please enter 'b' for buy or 's' for sell.")

# ---------------------------------------------------------------------------
# Prompt for live or test mode
# ---------------------------------------------------------------------------
while True:
    mode = input("Enter 't' for testing mode 🔧 or 'l' for live mode ⚠️ : ").strip().lower()
    if mode in ["t", "l"]:
        mode = "test" if mode == "t" else "live"
        confirm = input(f"You selected {mode.upper()} mode. Is this correct? (y/n): ").strip().lower()
        if confirm == "y":
            break
    else:
        print("Invalid input. Please enter 't' for testing mode or 'l' for live mode.")

# ---------------------------------------------------------------------------
# Prompt for bulk or specific coins
# ---------------------------------------------------------------------------
while True:
    many = "all coins in Crypto.xlsx" if tradeDirection == "buy" else "across your whole portfolio"
    scope = input(f"Enter 'a' for {many}, or 'c' for specific coins: ").strip().lower()
    if scope in ["a", "c"]:
        break
    print("Invalid input. Please enter 'a' or 'c'.")


def ask_coins(action: str) -> list:
    """Read a comma-separated list of coins: upper-case, no blanks or repeats."""
    while True:
        entry = input(f"Enter the coin symbols to {action}, separated by commas (e.g. BTC,UNI,HBAR): ")
        coins = list(dict.fromkeys(
            c.strip().upper().removesuffix("-USDT") for c in entry.split(",") if c.strip()
        ))
        if coins:
            return coins


# Each entry in `orders` is {"symbol": ..., "funds": ...} (buy) or {"symbol": ..., "size": ...} (sell)
orders = []
skippedSymbols = []

if scope == "c" and tradeDirection == "buy":
    # -----------------------------------------------------------------------
    # BUY chosen coins, total split equally
    # -----------------------------------------------------------------------
    try:
        symbols = {s["symbol"]: s for s in get_public_data("/api/v2/symbols")}
        usdt = sum(
            (Decimal(a.available or "0") for a in get_trade_accounts() if a.currency == "USDT"),
            Decimal("0"),
        )
    except Exception as e:
        print(f"Could not run the pre-buy checks: {e}")
        exit(1)

    while True:
        coins = ask_coins("BUY")
        unavailable = [
            c for c in coins
            if not (f"{c}-USDT" in symbols and symbols[f"{c}-USDT"]["enableTrading"])
        ]
        if not unavailable:
            break
        print(f"Not available for trading on KuCoin: {', '.join(unavailable)}")

    print(f"Available USDT in Trading account: ${usdt.quantize(Decimal('0.01'), rounding=ROUND_DOWN)}")

    CENT = Decimal("0.01")
    while True:
        total = ask_total(f"Enter the TOTAL USD amount to BUY across {len(coins)} coin(s): $")
        amount = (total / len(coins)).quantize(CENT, rounding=ROUND_DOWN)
        if amount <= 0:
            print(f"Amount too small. Enter at least ${CENT * len(coins)}.")
            continue

        _, amount_problems = check_buy(coins, amount, symbols, usdt)
        if amount_problems:
            print("\nNothing has been bought. Problems found:")
            for problem in amount_problems:
                print(f"  - {problem}")
            if input("Try a different amount? (y/n): ").strip().lower() != "y":
                exit(1)
            continue

        used = amount * len(coins)
        confirm = input(
            f"BUY {', '.join(coins)}: ${amount} each "
            f"(uses ${used}, leftover ${total - used}). Is this correct? (y/n): "
        ).strip().lower()
        if confirm == "y":
            break

    orders = [{"symbol": f"{coin}-USDT", "funds": str(amount)} for coin in coins]

elif scope == "c":
    # -----------------------------------------------------------------------
    # SELL chosen coins from your holdings, same USD amount for each
    # -----------------------------------------------------------------------
    try:
        holdings, _ = get_portfolio()
    except Exception as e:
        print(f"Could not load your portfolio: {e}")
        exit(1)

    by_symbol = {h["symbol"]: h for h in holdings}
    while True:
        coins = ask_coins("SELL")
        missing = [c for c in coins if f"{c}-USDT" not in by_symbol]
        if not missing:
            break
        print(f"No sellable balance in your Trading account for: {', '.join(missing)}")

    selected = [by_symbol[f"{c}-USDT"] for c in coins]
    for h in selected:
        print(f"{h['symbol']}: {h['available']} (~${h['value']:.2f})")

    while True:
        entry = input("Enter the USD amount to SELL of EACH coin, or 'all': $").strip().lower()
        try:
            each = None if entry == "all" else Decimal(entry).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        except InvalidOperation:
            print("Invalid input. Please enter a number or 'all'.")
            continue
        if each is not None and (not each.is_finite() or each <= 0):
            print("The amount must be greater than zero.")
            continue

        orders, skipped = [], []
        planned = Decimal("0")
        print(f"\n{'Symbol':<14}{'Sell USD':>12}   Quantity")
        for h in selected:
            usd = h["value"] if each is None else each
            if usd > h["value"]:
                reason = f"you only hold ~${h['value']:.2f}"
                ready = []
            else:
                reason = "below minimum order"
                ready, _ = plan_sells([h], usd)

            if ready:
                orders += ready
                planned += usd
                print(f"{h['symbol']:<14}{usd:>12.2f}   {ready[0]['size']}")
            else:
                skipped.append(h["symbol"])
                print(f"{h['symbol']:<14}{usd:>12.2f}   SKIPPED ({reason})")

        if not orders:
            print("Nothing can be sold with that amount.")
            if input("Try a different amount? (y/n): ").strip().lower() != "y":
                exit(1)
            continue

        print(f"Planned to sell: about ${planned:.2f} across {len(orders)} coin(s)")
        if input("Is this correct? (y/n): ").strip().lower() == "y":
            break

    skippedSymbols = skipped

elif tradeDirection == "buy":
    # -----------------------------------------------------------------------
    # BUY: coins come from Crypto.xlsx, total is split equally
    # -----------------------------------------------------------------------
    while True:
        confirm = input("Is your Crypto excel updated (y/n): ").strip().lower()
        if confirm == "y":
            break
        elif confirm == "n":
            print("Please update the 'Crypto.xlsx' file and run the script again.")
            exit(1)

    df = pd.read_excel("Crypto.xlsx")
    # Ignore blank rows so they don't take a share of the total
    coins = [str(c).strip().upper() for c in df["Symbol"].dropna() if str(c).strip()]
    if not coins:
        print("No symbols found in 'Crypto.xlsx'.")
        exit(1)

    print("\nChecking pairs and your USDT balance...")
    try:
        symbols = {s["symbol"]: s for s in get_public_data("/api/v2/symbols")}
        usdt = sum(
            (Decimal(a.available or "0") for a in get_trade_accounts() if a.currency == "USDT"),
            Decimal("0"),
        )
    except Exception as e:
        print(f"Could not run the pre-buy checks: {e}")
        exit(1)
    print(f"Available USDT in Trading account: ${usdt.quantize(Decimal('0.01'), rounding=ROUND_DOWN)}")

    CENT = Decimal("0.01")
    while True:
        total = ask_total(f"Enter the TOTAL USD amount to BUY across {len(coins)} coins: $")
        amount = (total / len(coins)).quantize(CENT, rounding=ROUND_DOWN)
        if amount <= 0:
            print(f"Amount too small. Enter at least ${CENT * len(coins)}.")
            continue

        file_problems, amount_problems = check_buy(coins, amount, symbols, usdt)
        if file_problems or amount_problems:
            print("\nNothing has been bought. Problems found:")
            for problem in file_problems + amount_problems:
                print(f"  - {problem}")
            if file_problems:
                print("Fix 'Crypto.xlsx' and run the script again.")
                exit(1)
            if input("Try a different amount? (y/n): ").strip().lower() != "y":
                exit(1)
            continue

        used = amount * len(coins)
        confirm = input(
            f"Total ${total} / {len(coins)} coins = ${amount} per coin "
            f"(uses ${used}, leftover ${total - used}). Is this correct? (y/n): "
        ).strip().lower()
        if confirm == "y":
            break

    orders = [{"symbol": coin + "-USDT", "funds": str(amount)} for coin in coins]

else:
    # -----------------------------------------------------------------------
    # SELL: coins come from KuCoin holdings, total is split by portfolio weight
    # -----------------------------------------------------------------------
    print("\nReading your KuCoin Trading account...")
    try:
        holdings, ignored = get_portfolio()
    except Exception as e:
        print(f"Could not load your portfolio: {e}")
        exit(1)

    if ignored:
        print(f"Ignored (no active USDT pair): {', '.join(ignored)}")

    portfolio_value = sum((h["value"] for h in holdings), Decimal("0"))
    if portfolio_value <= 0:
        print("No sellable holdings found.")
        exit(1)

    print(f"Sellable portfolio value: ${portfolio_value:.2f} across {len(holdings)} coins")

    while True:
        entry = input("Enter the TOTAL USD amount to SELL, or 'all': $").strip().lower()
        try:
            total = portfolio_value if entry == "all" else Decimal(entry).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        except InvalidOperation:
            print("Invalid input. Please enter a number or 'all'.")
            continue
        if not total.is_finite() or total <= 0:
            print("The amount must be greater than zero.")
            continue
        if total > portfolio_value:
            print(f"That's more than your sellable holdings (${portfolio_value:.2f}). Enter a smaller amount.")
            continue

        orders, skipped = plan_sells(holdings, total)

        print(f"\n{'Symbol':<14}{'Weight':>8}{'Sell USD':>12}   Quantity")
        for o in orders:
            print(f"{o['symbol']:<14}{o['weight']:>8.2%}{o['usd']:>12.2f}   {o['size']}")
        for s in skipped:
            print(f"{s['symbol']:<14}{s['weight']:>8.2%}{s['usd']:>12.2f}   SKIPPED (below minimum order)")

        if not orders:
            print("Every share is below the minimum order. Enter a larger amount.")
            continue

        planned = sum(o["usd"] for o in orders)
        print(f"Planned to sell: about ${planned:.2f} of ${total:.2f}")

        if input("Is this correct? (y/n): ").strip().lower() == "y":
            break

    skippedSymbols = [s["symbol"] for s in skipped]

# ---------------------------------------------------------------------------
# Order placement
# ---------------------------------------------------------------------------
side      = AddOrderReq.SideEnum.BUY if tradeDirection == "buy" else AddOrderReq.SideEnum.SELL
orderType = AddOrderReq.TypeEnum.MARKET   # "limit" → AddOrderReq.TypeEnum.LIMIT


def place_order(order: dict, client_oid: str):
    builder = (
        AddOrderReqBuilder()
        .set_client_oid(client_oid)
        .set_symbol(order["symbol"])
        .set_side(side)
        .set_type(orderType)
    )

    if tradeDirection == "buy":
        # Market buy: spend this coin's share of the total ("funds")
        builder.set_funds(order["funds"])
    else:
        # Market sell: sell a fixed coin quantity ("size")
        builder.set_size(order["size"])

    req = builder.build()

    if mode == "live":
        return order_api.add_order(req)
    else:
        return order_api.add_order_test(req)


def log_order_id(symbol: str, client_oid: str):
    with open(ORDER_LOG, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')},{symbol},{tradeDirection},{client_oid}\n")


def look_up_order(symbol: str, client_oid: str) -> str:
    """
    No clear reply was received, so ask KuCoin what happened to the order.
    Returns "ok", "failed" or "unknown".
    """
    print(f"[{symbol}] No clear reply — checking with KuCoin (ID {client_oid})...")
    req = GetOrderByClientOidReqBuilder().set_symbol(symbol).set_client_oid(client_oid).build()

    for attempt in range(5):
        time.sleep(2)
        try:
            found = order_api.get_order_by_client_oid(req)
        except Exception as e:
            print(f"[{symbol}] Check {attempt + 1}/5 failed ({e})")
            continue

        if not found.id or found.active:
            continue  # not visible yet, or still filling

        filled = Decimal(found.deal_size or "0")
        if filled > 0:
            print(f"[{symbol}] Order went through — filled {filled} for ${found.deal_funds} USDT")
            return "ok"
        print(f"[{symbol}] KuCoin received the order but nothing filled.")
        return "failed"

    print(f"[{symbol}] ❓ UNKNOWN — check your KuCoin order history before rerunning.")
    return "unknown"


def submit_order(order: dict) -> str:
    """Send one order. Returns "ok", "failed", "unknown" or "stop"."""
    symbol = order["symbol"]

    for attempt in range(2):
        client_oid = str(uuid.uuid4())
        if mode == "live":
            try:
                log_order_id(symbol, client_oid)
            except OSError as e:
                print(f"[{symbol}] Not sent — could not write {ORDER_LOG} ({e}).")
                return "failed"

        try:
            response = place_order(order, client_oid)
            if response.order_id:
                print(f"[{symbol}] Order placed — orderId: {response.order_id}")
                return "ok"
            error = "reply had no order ID"
            code, rejected = "", False
        except RestError as e:
            error = str(e)
            if e.response is not None:
                code = str(e.response.code)
                rejected = not code.startswith("5")  # 5xxxxx = KuCoin server trouble
            else:
                code = ""
                # HTTP 4xx means KuCoin refused it; anything else is unclear
                rejected = "Invalid status code: 4" in error and "Invalid status code: 408" not in error
        except Exception as e:
            error, code, rejected = str(e), "", False

        if code == "400002" or "400002" in error:
            print(f"[{symbol}] ❌ Clock out of sync with KuCoin (error 400002). Sync it and re-run.")
            return "stop"

        if not rejected:
            print(f"[{symbol}] Problem sending order: {error}")
            # Test orders are never executed, so there is nothing to look up
            return look_up_order(symbol, client_oid) if mode == "live" else "failed"

        if attempt == 0 and (code == "429000" or "Invalid status code: 429" in error):
            print(f"[{symbol}] Rate limit hit — waiting 10s then retrying…")
            time.sleep(10)
            continue

        print(f"[{symbol}] Rejected — {error}")
        return "failed"


successfullOrders = 0
unsuccessfullOrders = len(skippedSymbols)
unsuccessfullOrdersList = list(skippedSymbols)
unknownOrdersList = []

print(f"\nTHIS IS A {mode.upper()} {tradeDirection.upper()} 📈\n")

for index, order in enumerate(orders):
    result = submit_order(order)
    if result == "ok":
        successfullOrders += 1
    elif result == "unknown":
        unknownOrdersList.append(order["symbol"])
    else:
        unsuccessfullOrders += 1
        unsuccessfullOrdersList.append(order["symbol"])

    if result == "stop":
        not_sent = [o["symbol"] for o in orders[index + 1:]]
        unsuccessfullOrders += len(not_sent)
        unsuccessfullOrdersList.extend(not_sent)
        break


print(f"\nTotal successful orders ✅: {successfullOrders}")
if unsuccessfullOrders > 0:
    print(f"Total unsuccessful orders ❌: {unsuccessfullOrders}")
    print("Unsuccessful symbols:", ", ".join(unsuccessfullOrdersList))
if unknownOrdersList:
    print(f"Orders with UNKNOWN result ❓: {', '.join(unknownOrdersList)}")
    print("Check your KuCoin order history before rerunning.")