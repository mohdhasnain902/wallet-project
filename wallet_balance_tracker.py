#!/usr/bin/env python3
"""
wallet_balance_tracker.py - address-based balance tracker.

RECONSTRUCTION NOTE
===================
The original temporary file was deleted while reverting a test, and no backup
or git copy exists. This is a fresh implementation of the same idea: it takes
addresses (never seed phrases) and checks balances across EVM, Bitcoin, TRON,
and Solana. It is not byte-identical to the lost file, but it is standalone
and does not require Django or the database.

Input
-----
CSV with a header containing an address column. Recognized header names:
address, addr, wallet, account. Optional columns: chain, label.
  chain may be evm, bitcoin, tron, or solana. If omitted, the address is
  auto-detected. An EVM address is checked on every EVM chain.

Or pass addresses directly:
  python wallet_balance_tracker.py 0x... bc1... --out results.csv

Output
-----
CSV with: address, chain, asset, amount, usd, status
Status is ok, error, or price_missing. A zero balance is ok with 0.00 USD.
An error means the chain/asset could not be checked, not that it is zero.

Environment
-----------
ETH_RPC, BSC_RPC, POLYGON_RPC, ARBITRUM_RPC, OPTIMISM_RPC, BASE_RPC,
AVALANCHERPC, GNOSIS_RPC, RONIN_RPC, FANTOM_RPC override the public defaults.
TRON_API_KEY adds a TronGrid pro API key. SOLANA_RPC overrides the Solana
endpoint. Prices come from CoinGecko's public API.
"""

import argparse
import csv
import json
import os
import sys
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

import requests
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware


EVM_CHAINS = {
    "ethereum": {
        "env": "ETH_RPC",
        "rpc": "https://eth-mainnet.public.blastapi.io",
        "poa": False,
    },
    "bsc": {
        "env": "BSC_RPC",
        "rpc": "https://bsc-dataseed1.binance.org",
        "poa": True,
    },
    "polygon": {
        "env": "POLYGON_RPC",
        "rpc": "https://polygon.drpc.org",
        "poa": True,
    },
    "arbitrum": {
        "env": "ARBITRUM_RPC",
        "rpc": "https://arb1.arbitrum.io/rpc",
        "poa": False,
    },
    "optimism": {
        "env": "OPTIMISM_RPC",
        "rpc": "https://mainnet.optimism.io",
        "poa": False,
    },
    "base": {
        "env": "BASE_RPC",
        "rpc": "https://mainnet.base.org",
        "poa": False,
    },
    "avalanche": {
        "env": "AVALANCHERPC",
        "rpc": "https://api.avax.network/ext/bc/C/rpc",
        "poa": False,
    },
    "gnosis": {
        "env": "GNOSIS_RPC",
        "rpc": "https://rpc.gnosischain.com",
        "poa": True,
    },
    "ronin": {
        "env": "RONIN_RPC",
        "rpc": "https://api.roninchain.com/rpc",
        "poa": False,
    },
    "fantom": {
        "env": "FANTOM_RPC",
        "rpc": "https://fantom.drpc.org",
        "poa": False,
    },
}

TOKEN_CONTRACTS = {
    "ethereum": [
        ("USDT", "0xdAC17F958D2ee523a2206206994597C13D831ec7"),
        ("USDC", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"),
    ],
    "bsc": [
        ("USDT", "0x55d398326f99059fF775485246999027B3197955"),
        ("USDC", "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d"),
    ],
    "polygon": [
        ("USDT", "0xc2132D05D31c914a87C6611C10748AEb04B58e8F"),
        ("USDC", "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"),
    ],
    "arbitrum": [
        ("USDT", "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9"),
        ("USDC", "0xFF970A61A04b1cA14834A43f5dE4533eBDDB5CC8"),
    ],
    "optimism": [
        ("USDT", "0x94b008aA00579c1307B0EF2c499aD98a8ce58e58"),
        ("USDC", "0x7F5c764cBc14f9669B88837ca1490cCa17c31607"),
    ],
    "base": [
        ("USDC", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"),
        ("USDT", "0xfde4C96c8593536E31F229EA8f37b2ADa2699bb2"),
    ],
    "avalanche": [
        ("USDT", "0x9702230A8Ea53601f5cD2dc00fDBc13d4dF4A8c7"),
        ("USDC", "0xB97EF9Ef8734C71904D8002F8b6Bc66Dd9c48a6E"),
    ],
}

ERC20_ABI = [
    {
        "constant": True,
        "inputs": [{"name": "_owner", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "balance", "type": "uint256"}],
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [],
        "name": "decimals",
        "outputs": [{"name": "", "type": "uint8"}],
        "type": "function",
    },
]

PRICE_IDS = {
    "ETH": "ethereum",
    "BTC": "bitcoin",
    "TRX": "tron",
    "SOL": "solana",
    "USDT": "tether",
    "USDC": "usd-coin",
}

SOL_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
}

SOL_TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"

PRICE_CACHE: Dict[str, float] = {}
PRICE_CACHE_TS = 0.0
PRICE_TTL = 300


@dataclass
class Row:
    address: str
    chain: str
    asset: str
    amount: Optional[Decimal]
    usd: Optional[Decimal]
    status: str


def _checksum(value: str) -> str:
    try:
        return Web3.to_checksum_address(value)
    except Exception:
        return value


def fetch_prices(force: bool = False) -> Dict[str, float]:
    global PRICE_CACHE, PRICE_CACHE_TS
    now = time.time()
    if PRICE_CACHE and not force and now - PRICE_CACHE_TS < PRICE_TTL:
        return PRICE_CACHE
    ids = ["ethereum", "bitcoin", "tron", "solana", "tether", "usd-coin"]
    prices: Dict[str, float] = {}
    for attempt in range(2):
        try:
            resp = requests.get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={"ids": ",".join(ids), "vs_currencies": "usd"},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                reverse = {v: k for k, v in PRICE_IDS.items()}
                for coin_id, symbol in reverse.items():
                    try:
                        price = float(data[coin_id]["usd"])
                    except Exception:
                        continue
                    if price > 0:
                        prices[symbol] = price
                if prices:
                    PRICE_CACHE = prices
                    PRICE_CACHE_TS = time.time()
                    return PRICE_CACHE
            break
        except Exception:
            if attempt == 0:
                time.sleep(2)
    return PRICE_CACHE


def _row(address: str, chain: str, asset: str, amount: Optional[Decimal],
         status: str = "ok") -> Row:
    if amount is None:
        return Row(address, chain, asset, None, None, status)
    if amount == 0:
        return Row(address, chain, asset, Decimal("0"), Decimal("0.00"), "ok")
    price = PRICE_CACHE.get(PRICE_IDS.get(asset, ""))
    if price is None:
        if status == "ok":
            status = "price_missing"
        return Row(address, chain, asset, amount, None, status)
    usd = (amount * Decimal(str(price))).quantize(Decimal("0.01"))
    return Row(address, chain, asset, amount, usd, "ok")


class Tracker:
    def __init__(self) -> None:
        self._w3 = {}

    def _get_web3(self, chain: str):
        if chain in self._w3:
            return self._w3[chain]
        cfg = EVM_CHAINS.get(chain)
        if not cfg:
            self._w3[chain] = None
            return None
        url = os.getenv(cfg["env"], cfg["rpc"])
        try:
            w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": (10, 30)}))
            w3.eth.block_number
            if cfg.get("poa"):
                w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
            self._w3[chain] = w3
            return w3
        except Exception:
            self._w3[chain] = None
            return None

    def check_evm(self, address: str) -> List[Row]:
        rows: List[Row] = []
        for chain in EVM_CHAINS:
            rows.extend(self._check_evm_chain(address, chain))
        return rows

    def _check_evm_chain(self, address: str, chain: str) -> List[Row]:
        w3 = self._get_web3(chain)
        if w3 is None:
            return [_row(address, chain, "native", None, "error")]
        rows: List[Row] = []
        try:
            wei = w3.eth.get_balance(address)
            rows.append(_row(address, chain, "native", Decimal(wei) / Decimal(10) ** 18))
        except Exception:
            rows.append(_row(address, chain, "native", None, "error"))
        for symbol, contract in TOKEN_CONTRACTS.get(chain, []):
            try:
                contract_obj = w3.eth.contract(address=_checksum(contract), abi=ERC20_ABI)
                raw = contract_obj.functions.balanceOf(address).call()
                decimals = contract_obj.functions.decimals().call()
                amount = Decimal(raw) / (Decimal(10) ** int(decimals))
                rows.append(_row(address, chain, symbol, amount))
            except Exception:
                rows.append(_row(address, chain, symbol, None, "error"))
        return rows

    def check_bitcoin(self, address: str) -> List[Row]:
        for base in ("https://blockstream.info/api", "https://mempool.space/api"):
            try:
                resp = requests.get(f"{base}/address/{address}", timeout=15)
                if resp.status_code != 200:
                    continue
                stats = resp.json().get("chain_stats", {})
                sats = int(stats.get("funded_txo_sum", 0)) - int(
                    stats.get("spent_txo_sum", 0)
                )
                return [_row(address, "bitcoin", "BTC", Decimal(sats) / Decimal(10) ** 8)]
            except Exception:
                continue
        return [_row(address, "bitcoin", "BTC", None, "error")]

    def _tron_decimals(self, token_id: str) -> Optional[int]:
        try:
            resp = requests.get(
                f"https://api.trongrid.io/tokeninfo/{token_id}", timeout=15
            )
            if resp.status_code == 200:
                return int(resp.json().get("decimals", 0))
        except Exception:
            pass
        return None

    def check_tron(self, address: str) -> List[Row]:
        rows: List[Row] = []
        headers = {}
        key = os.getenv("TRON_API_KEY")
        if key:
            headers["TRON-PRO-API-KEY"] = key
        try:
            resp = requests.get(
                "https://api.trongrid.io/wallet/getaccount",
                params={"address": address},
                headers=headers,
                timeout=15,
            )
            if resp.status_code == 200:
                sun = int(resp.json().get("balance", 0))
                rows.append(_row(address, "tron", "TRX", Decimal(sun) / Decimal(10) ** 6))
            else:
                rows.append(_row(address, "tron", "TRX", None, "error"))
        except Exception:
            rows.append(_row(address, "tron", "TRX", None, "error"))
        try:
            resp = requests.get(
                f"https://api.trongrid.io/v1/accounts/{address}/tokens/trc20",
                headers=headers,
                timeout=15,
            )
            if resp.status_code == 200:
                for item in resp.json().get("data", []):
                    token_id = item.get("token_id")
                    decimals = self._tron_decimals(token_id)
                    if decimals is None:
                        rows.append(_row(address, "tron", f"TRC20:{token_id[:8]}", None, "error"))
                        continue
                    raw = Decimal(str(item.get("balance", "0")))
                    rows.append(
                        _row(
                            address,
                            "tron",
                            item.get("symbol") or f"TRC20:{token_id[:8]}",
                            raw / (Decimal(10) ** decimals),
                        )
                    )
            elif resp.status_code != 404:
                rows.append(_row(address, "tron", "TRC20_TOKENS", None, "error"))
        except Exception:
            rows.append(_row(address, "tron", "TRC20_TOKENS", None, "error"))
        return rows

    def check_solana(self, address: str) -> List[Row]:
        rows: List[Row] = []
        url = os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com")
        try:
            resp = requests.post(
                url,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "getBalance",
                    "params": [address],
                },
                timeout=15,
            )
            lamports = int(resp.json()["result"]["value"])
            rows.append(_row(address, "solana", "SOL", Decimal(lamports) / Decimal(10) ** 9))
        except Exception:
            rows.append(_row(address, "solana", "SOL", None, "error"))
        try:
            resp = requests.post(
                url,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "getTokenAccountsByOwner",
                    "params": [
                        address,
                        SOL_TOKEN_PROGRAM,
                        {"encoding": "jsonParsed"},
                    ],
                },
                timeout=15,
            )
            for account in resp.json().get("result", []):
                info = account["account"]["data"]["parsed"]["info"]
                token_amount = info.get("tokenAmount", {})
                decimals = int(token_amount.get("decimals", 0))
                raw = Decimal(str(token_amount.get("amount", "0")))
                mint = info.get("mint", "")
                symbol = SOL_MINTS.get(mint, f"TOKEN:{mint[:8]}")
                rows.append(
                    _row(address, "solana", symbol, raw / (Decimal(10) ** decimals))
                )
        except Exception:
            rows.append(_row(address, "solana", "SPL_TOKENS", None, "error"))
        return rows


def detect_chain(address: str) -> str:
    value = address.strip()
    if value.startswith("0x") and len(value) == 42:
        return "evm"
    if value.startswith("bc1"):
        return "bitcoin"
    if (value.startswith("1") or value.startswith("3")) and 26 <= len(value) <= 35:
        return "bitcoin"
    if value.startswith("T") and len(value) == 34:
        return "tron"
    return "solana"


def read_addresses(path: str) -> List[Tuple[str, str, str]]:
    """Return (address, chain, label) entries. chain may be empty for auto-detect."""
    entries: List[Tuple[str, str, str]] = []
    lowered = path.lower()
    if lowered.endswith(".json"):
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            data = data.get("addresses") or data.get("wallets") or []
        for item in data:
            if isinstance(item, str):
                entries.append((item, "", ""))
            elif isinstance(item, dict):
                address = (
                    item.get("address")
                    or item.get("addr")
                    or item.get("wallet")
                    or ""
                )
                chain = item.get("chain") or item.get("network") or ""
                label = item.get("label") or item.get("name") or ""
                if address:
                    entries.append((str(address), str(chain), str(label)))
        return entries
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        sample = handle.read(2048)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample)
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(handle, dialect=dialect)
        fields = reader.fieldnames or []
        lookup = {name.strip().lower(): name for name in fields if name}
        address_key = next(
            (
                original
                for original_name, original in lookup.items()
                if original_name in ("address", "addr", "wallet", "account")
            ),
            None,
        )
        chain_key = next(
            (
                original
                for original_name, original in lookup.items()
                if original_name in ("chain", "network")
            ),
            None,
        )
        label_key = next(
            (
                original
                for original_name, original in lookup.items()
                if original_name in ("label", "name")
            ),
            None,
        )
        if address_key is None:
            raise SystemExit("CSV needs an address column: address, addr, wallet, or account")
        for row in reader:
            address = (row.get(address_key) or "").strip()
            if not address:
                continue
            chain = (row.get(chain_key) or "").strip().lower() if chain_key else ""
            label = (row.get(label_key) or "").strip() if label_key else ""
            entries.append((address, chain, label))
    return entries


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check balances for a list of addresses across EVM, Bitcoin, TRON, and Solana."
    )
    parser.add_argument(
        "targets",
        nargs="*",
        help="CSV/JSON file, or addresses separated by spaces",
    )
    parser.add_argument("--out", default="wallet_balances_tracker.csv", help="Output CSV path")
    parser.add_argument("--no-tokens", action="store_true", help="Check native balances only")
    parser.add_argument("--json", action="store_true", help="Also write a JSON summary")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if not args.targets:
        print("No input provided. Pass a CSV/JSON file or addresses.", file=sys.stderr)
        return 2

    entries: List[Tuple[str, str, str]] = []
    for target in args.targets:
        if os.path.exists(target):
            entries.extend(read_addresses(target))
        else:
            entries.append((target, "", ""))

    if not entries:
        print("No addresses found in input.", file=sys.stderr)
        return 2

    fetch_prices()
    tracker = Tracker()
    all_rows: List[Row] = []

    for address, forced_chain, label in entries:
        address = address.strip()
        if not address:
            continue
        chain = forced_chain or detect_chain(address)
        if chain == "evm":
            rows = tracker.check_evm(address)
            if args.no_tokens:
                rows = [r for r in rows if r.asset == "native"]
        elif chain == "bitcoin":
            rows = tracker.check_bitcoin(address)
        elif chain == "tron":
            rows = tracker.check_tron(address)
            if args.no_tokens:
                rows = [r for r in rows if r.asset == "TRX"]
        elif chain == "solana":
            rows = tracker.check_solana(address)
            if args.no_tokens:
                rows = [r for r in rows if r.asset == "SOL"]
        else:
            rows = [_row(address, chain, "UNKNOWN", None, "error")]
        for row in rows:
            row.address = address
            all_rows.append(row)

    fieldnames = ["address", "chain", "asset", "amount", "usd", "status"]
    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in all_rows:
            writer.writerow(
                {
                    "address": row.address,
                    "chain": row.chain,
                    "asset": row.asset,
                    "amount": "" if row.amount is None else f"{row.amount:.18f}".rstrip("0").rstrip("."),
                    "usd": "" if row.usd is None else f"{row.usd:.2f}",
                    "status": row.status,
                }
            )

    total = sum(
        (row.usd for row in all_rows if row.usd is not None),
        Decimal("0"),
    )
    errors = sum(1 for row in all_rows if row.status == "error")
    missing_prices = sum(1 for row in all_rows if row.status == "price_missing")
    print(f"Addresses: {len({e[0] for e in entries})}")
    print(f"Rows: {len(all_rows)}")
    print(f"Errors: {errors}")
    print(f"Missing prices: {missing_prices}")
    print(f"Total USD: ${total:,.2f}")
    print(f"Wrote: {args.out}")
    if args.json:
        summary = {
            "addresses": len({e[0] for e in entries}),
            "rows": len(all_rows),
            "errors": errors,
            "missing_prices": missing_prices,
            "total_usd": str(total),
            "output": args.out,
        }
        with open(args.out + ".json", "w", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())