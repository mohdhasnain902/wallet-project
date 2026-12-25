import os
import time
from dataclasses import dataclass
from decimal import Decimal

import requests
from django.utils import timezone
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware

from .models import Balance, WalletAddress
from .history import record_history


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
        "env": "AVALANCHE_RPC",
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

NATIVE_PRICES = {
    "ethereum": "ETH",
    "bsc": "BNB",
    "polygon": "POL",
    "arbitrum": "ETH",
    "optimism": "ETH",
    "base": "ETH",
    "avalanche": "AVAX",
    "fantom": "FTM",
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


@dataclass
class Row:
    wallet_address_id: int
    chain: str
    asset: str
    amount: object  # Decimal or None
    status: str  # ok, error, price_missing
    usd: object = None  # Decimal or None


PRICE_CACHE = {"data": {}, "ts": 0.0}
PRICE_TTL_SECONDS = 300


def _checksum_address(value: str) -> str:
    try:
        return Web3.to_checksum_address(value)
    except Exception:
        return value


class Checker:
    def __init__(self):
        self._w3 = {}
        self.prices = {}

    def fetch_prices(self):
        now = time.time()
        if PRICE_CACHE["data"] and now - PRICE_CACHE["ts"] < PRICE_TTL_SECONDS:
            self.prices = dict(PRICE_CACHE["data"])
            return
        prices = self._fetch_prices_once()
        if not prices:
            time.sleep(2)
            prices = self._fetch_prices_once()
        if prices:
            PRICE_CACHE["data"] = prices
            PRICE_CACHE["ts"] = now
        self.prices = dict(PRICE_CACHE["data"])

    def _fetch_prices_once(self):
        ids = [
            "ethereum",
            "bitcoin",
            "tron",
            "solana",
            "tether",
            "usd-coin",
        ]
        try:
            resp = requests.get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={"ids": ",".join(ids), "vs_currencies": "usd"},
                timeout=15,
            )
            if resp.status_code != 200:
                return {}
            data = resp.json()
            reverse = {v: k for k, v in PRICE_IDS.items()}
            prices = {}
            for coin_id, symbol in reverse.items():
                try:
                    price = float(data[coin_id]["usd"])
                except Exception:
                    continue
                if price > 0:
                    prices[symbol] = price
            return prices
        except Exception:
            return {}

    def _row(self, chain, asset, amount, status="ok"):
        if amount is None:
            return Row(0, chain, asset, None, status, None)
        if amount == 0:
            return Row(0, chain, asset, amount, "ok", Decimal("0.00"))
        # Native EVM amounts are stored as "native" but are priced under the
        # chain's native symbol (ETH, etc.).
        price_asset = NATIVE_PRICES.get(chain, asset) if asset == "native" else asset
        price = self.prices.get(price_asset)
        if price is None:
            price = self.prices.get(PRICE_IDS.get(price_asset))
        if price is None:
            if status == "ok":
                status = "price_missing"
            return Row(0, chain, asset, amount, status, None)
        usd = (amount * Decimal(str(price))).quantize(Decimal("0.01"))
        return Row(0, chain, asset, amount, "ok", usd)

    def _get_web3(self, chain):
        if chain in self._w3:
            return self._w3[chain]
        cfg = EVM_CHAINS.get(chain)
        if not cfg:
            return None
        url = os.getenv(cfg["env"], cfg["rpc"])
        try:
            w3 = Web3(
                Web3.HTTPProvider(url, request_kwargs={"timeout": (5, 15)})
            )
            w3.eth.block_number
            if cfg.get("poa"):
                w3.middleware_onion.inject(
                    ExtraDataToPOAMiddleware, layer=0
                )
            self._w3[chain] = w3
            return w3
        except Exception:
            self._w3[chain] = None
            return None

    def check_address(self, wa: WalletAddress):
        if wa.chain == "evm":
            rows = []
            for chain in EVM_CHAINS:
                rows.extend(self._check_evm_address(wa, chain))
            return rows
        if wa.chain == "bitcoin":
            return self._check_bitcoin(wa)
        if wa.chain == "tron":
            return self._check_tron(wa)
        if wa.chain == "solana":
            return self._check_solana(wa)
        return [self._row(wa.chain, "UNKNOWN", None, "error")]

    def _check_evm_address(self, wa: WalletAddress, chain: str):
        w3 = self._get_web3(chain)
        if w3 is None:
            rows = [self._row(chain, "native", None, "error")]
            for symbol, contract in TOKEN_CONTRACTS.get(chain, []):
                rows.append(self._row(chain, symbol, None, "error"))
            return rows

        rows = []
        try:
            wei = w3.eth.get_balance(wa.address)
            amount = Decimal(wei) / (Decimal(10) ** 18)
            rows.append(self._row(chain, "native", amount))
        except Exception:
            rows.append(self._row(chain, "native", None, "error"))

        for symbol, contract in TOKEN_CONTRACTS.get(chain, []):
            try:
                contract_obj = w3.eth.contract(
                    address=_checksum_address(contract), abi=ERC20_ABI
                )
                raw = contract_obj.functions.balanceOf(wa.address).call()
                decimals = contract_obj.functions.decimals().call()
                amount = Decimal(raw) / (Decimal(10) ** int(decimals))
                rows.append(self._row(chain, symbol, amount))
            except Exception:
                rows.append(self._row(chain, symbol, None, "error"))
        return rows

    def _check_bitcoin(self, wa: WalletAddress):
        for base in (
            "https://blockstream.info/api",
            "https://mempool.space/api",
        ):
            try:
                resp = requests.get(
                    f"{base}/address/{wa.address}", timeout=15
                )
                if resp.status_code != 200:
                    continue
                stats = resp.json().get("chain_stats", {})
                sats = int(stats.get("funded_txo_sum", 0)) - int(
                    stats.get("spent_txo_sum", 0)
                )
                return [self._row("bitcoin", "BTC", Decimal(sats) / Decimal(10**8))]
            except Exception:
                continue
        return [self._row("bitcoin", "BTC", None, "error")]

    def _tron_decimals(self, token_id):
        try:
            resp = requests.get(
                f"https://api.trongrid.io/tokeninfo/{token_id}",
                timeout=15,
            )
            if resp.status_code == 200:
                return int(resp.json().get("decimals", 0))
        except Exception:
            pass
        return None

    def _check_tron(self, wa: WalletAddress):
        rows = []
        headers = {}
        key = os.getenv("TRON_API_KEY")
        if key:
            headers["TRON-PRO-API-KEY"] = key

        try:
            resp = requests.get(
                "https://api.trongrid.io/wallet/getaccount",
                params={"address": wa.address},
                headers=headers,
                timeout=15,
            )
            if resp.status_code == 200:
                sun = int(resp.json().get("balance", 0))
                rows.append(
                    self._row("tron", "TRX", Decimal(sun) / Decimal(10**6))
                )
            else:
                rows.append(self._row("tron", "TRX", None, "error"))
        except Exception:
            rows.append(self._row("tron", "TRX", None, "error"))

        try:
            resp = requests.get(
                f"https://api.trongrid.io/v1/accounts/{wa.address}/tokens/trc20",
                headers=headers,
                timeout=15,
            )
            if resp.status_code == 200:
                for item in resp.json().get("data", []):
                    token_id = item.get("token_id")
                    decimals = self._tron_decimals(token_id)
                    if decimals is None:
                        rows.append(
                            self._row(
                                "tron",
                                f"TRC20:{token_id[:8]}",
                                None,
                                "error",
                            )
                        )
                        continue
                    raw = Decimal(str(item.get("balance", "0")))
                    rows.append(
                        self._row(
                            "tron",
                            item.get("symbol") or f"TRC20:{token_id[:8]}",
                            raw / (Decimal(10) ** decimals),
                        )
                    )
            elif resp.status_code == 404:
                # No TRC-20 token holdings.
                pass
            else:
                rows.append(self._row("tron", "TRC20_TOKENS", None, "error"))
        except Exception:
            rows.append(self._row("tron", "TRC20_TOKENS", None, "error"))
        return rows

    def _check_solana(self, wa: WalletAddress):
        rows = []
        url = os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com")

        try:
            resp = requests.post(
                url,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "getBalance",
                    "params": [wa.address],
                },
                timeout=15,
            )
            lamports = int(resp.json()["result"]["value"])
            rows.append(
                self._row("solana", "SOL", Decimal(lamports) / Decimal(10**9))
            )
        except Exception:
            rows.append(self._row("solana", "SOL", None, "error"))

        try:
            resp = requests.post(
                url,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "getTokenAccountsByOwner",
                    "params": [
                        wa.address,
                        {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"},
                        {"encoding": "jsonParsed"},
                    ],
                },
                timeout=20,
            )
            if resp.status_code != 200:
                raise Exception(f"Solana RPC HTTP {resp.status_code}")
            data = resp.json()
            if data.get("error"):
                raise Exception(data["error"].get("message", "Solana RPC error"))
            if isinstance(data, list):
                accounts = data
            elif isinstance(data.get("result"), dict):
                accounts = data["result"].get("value", [])
            elif isinstance(data, dict) and "value" in data:
                accounts = data["value"]
            else:
                accounts = data.get("result", [])
            for account in accounts:
                info = account["account"]["data"]["parsed"]["info"]
                token_amount = info.get("tokenAmount", {})
                decimals = int(token_amount.get("decimals", 0))
                raw = Decimal(str(token_amount.get("amount", "0")))
                mint = info.get("mint", "")
                symbol = SOL_MINTS.get(mint, f"TOKEN:{mint[:8]}")
                rows.append(
                    self._row(
                        "solana",
                        symbol,
                        raw / (Decimal(10) ** decimals),
                    )
                )
        except Exception:
            rows.append(self._row("solana", "SPL_TOKENS", None, "error"))
        return rows

    def check_wallet(self, wallet):
        if not self.prices:
            self.fetch_prices()

        rows = []
        for wa in wallet.addresses.all():
            for row in self.check_address(wa):
                row.wallet_address_id = wa.id
                rows.append(row)

        Balance.objects.filter(wallet_address__wallet=wallet).delete()
        for row in rows:
            Balance.objects.create(
                wallet_address_id=row.wallet_address_id,
                chain=row.chain,
                asset=row.asset,
                amount=row.amount,
                usd=row.usd,
                status=row.status,
            )
        record_history(wallet, rows)

        any_error = any(
            r.amount is None or r.status == "error" for r in rows
        )
        price_missing = any(r.status == "price_missing" for r in rows)
        has_funds = any(
            r.amount is not None and r.amount > 0 for r in rows
        )

        if any_error:
            wallet.last_check_status = "partial"
        elif price_missing:
            wallet.last_check_status = "partial"
        elif has_funds:
            wallet.last_check_status = "funded"
        else:
            wallet.last_check_status = "empty"
        wallet.last_checked_at = timezone.now()
        wallet.save(update_fields=["last_checked_at", "last_check_status"])
        return rows