#!/usr/bin/env python3
"""
Wallet Seed Phrase Checker - Class-based version
Check balances for seed phrases passed directly to methods.
"""

import csv
import os
from typing import List, Dict, Optional, Tuple, Any
from dataclasses import dataclass, asdict
from pathlib import Path

# Third-party imports
from bip_utils import (
    Bip39SeedGenerator, Bip39MnemonicValidator, Bip44, Bip44Coins, Bip44Changes,
    Bip84, Bip84Coins
)
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware
import requests
from dotenv import load_dotenv

load_dotenv()

# Token contract addresses and price ids (shared with the Django app).
try:
    from dashboard.wallet_core import (
        PRICE_IDS,
        TOKEN_CONTRACTS as _SHARED_TOKEN_CONTRACTS,
    )
except ImportError:  # standalone use outside the repo
    PRICE_IDS = {
        "ETH": "ethereum",
        "BTC": "bitcoin",
        "TRX": "tron",
        "SOL": "solana",
        "USDT": "tether",
        "USDC": "usd-coin",
        "BNB": "binancecoin",
        "POL": "polygon-ecosystem-token",
        "AVAX": "avalanche-2",
        "FTM": "fantom",
        "XDAI": "xdai",
        "RON": "ronin",
        "WETH": "weth",
        "WBTC": "wrapped-bitcoin",
        "BUSD": "binance-usd",
        "USDC.e": "usd-coin",
        "WXDAI": "xdai",
        "WFTM": "fantom",
    }
    _SHARED_TOKEN_CONTRACTS = {
        "ethereum": [
            ("USDT", "0xdAC17F958D2ee523a2206206994597C13D831ec7"),
            ("USDC", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"),
            ("WETH", "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"),
            ("WBTC", "0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599"),
        ],
        "bsc": [
            ("USDT", "0x55d398326f99059fF775485246999027B3197955"),
            ("USDC", "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d"),
            ("BUSD", "0xe9e7CEA3DedcA5984780Bafc599bD69ADd087D56"),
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
        "avalanche": [
            ("USDT", "0x9702230A8Ea53601f5cD2dc00fDBc13d4dF4A8c7"),
            ("USDC", "0xB97EF9Ef8734C71904D8002F8b6Bc66Dd9c48a6E"),
        ],
        "gnosis": [
            ("USDC.e", "0xDDAfbb505AD21BfD2E4E4d2c7d9d60F2b8F8e3F8"),
            ("WXDAI", "0xe91D153E0b41518A2Ce8Dd3D7944Fa863463a97d"),
        ],
        "ronin": [
            ("USDC", "0x0b7007c13325C48911F73A21e4214B6f8cD0599d"),
        ],
        "base": [
            ("USDC", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"),
            ("USDT", "0xfde4C96c8593536E31F229EA8f37b2ADa2699bb2"),
        ],
        "fantom": [
            ("USDC", "0x04C9A0330f1b91bc4d0eAe69c1e94bT8aFBB5e0e"),
            ("WFTM", "0x21be370D5312f44cB42ce377BC9b8a0cEF1A4C83"),
        ],
    }


# ─── Configuration ───
DEFAULT_RPC_ENDPOINTS = {
    "ethereum": os.getenv("ETH_RPC", "https://eth-mainnet.public.blastapi.io"),
    "bsc": os.getenv("BSC_RPC", "https://bsc-dataseed1.binance.org"),
    "polygon": os.getenv("POLYGON_RPC", "https://polygon.drpc.org"),
    "arbitrum": os.getenv("ARBITRUM_RPC", "https://arb1.arbitrum.io/rpc"),
    "optimism": os.getenv("OPTIMISM_RPC", "https://mainnet.optimism.io"),
    "avalanche": os.getenv("AVALANCHE_RPC", "https://api.avax.network/ext/bc/C/rpc"),
    "ronin": os.getenv("RONIN_RPC", "https://api.roninchain.com/rpc"),
    "base": os.getenv("BASE_RPC", "https://mainnet.base.org"),
    "gnosis": os.getenv("GNOSIS_RPC", "https://rpc.gnosischain.com"),
    "fantom": os.getenv("FANTOM_RPC", "https://fantom.drpc.org"),
}

# BIP44 Coin Types (SLIP-44)
COIN_TYPES = {
    "ethereum": 60,
    "bitcoin": 0,
    "bitcoin_testnet": 1,
}

# Native asset per EVM chain, used to price native balance rows.
NATIVE_PRICES = {
    "ethereum": "ETH",
    "bsc": "BNB",
    "polygon": "POL",
    "arbitrum": "ETH",
    "optimism": "ETH",
    "base": "ETH",
    "avalanche": "AVAX",
    "gnosis": "XDAI",
    "ronin": "RON",
    "fantom": "FTM",
}

# Wallet platform derivation configurations
WALLET_PLATFORMS = {
    "MetaMask": {
        "derivation": "bip44",
        "coin": Bip44Coins.ETHEREUM,
        "coin_type": COIN_TYPES["ethereum"],
        "account": 0,
        "change": Bip44Changes.CHAIN_EXT,
        "address_index": 0,
        "chains": ["ethereum", "bsc", "polygon", "arbitrum", "optimism"],
        "note": "Standard Ethereum derivation m/44'/60'/0'/0/0"
    },
    "Trust Wallet": {
        "derivation": "bip44",
        "coin": Bip44Coins.ETHEREUM,
        "coin_type": COIN_TYPES["ethereum"],
        "account": 0,
        "change": Bip44Changes.CHAIN_EXT,
        "address_index": 0,
        "chains": ["ethereum", "bsc", "polygon"],
        "note": "Same as MetaMask for Ethereum; also supports multi-coin"
    },
    "Ronin Wallet": {
        "derivation": "bip44",
        "coin": Bip44Coins.ETHEREUM,
        "coin_type": COIN_TYPES["ethereum"],
        "account": 0,
        "change": Bip44Changes.CHAIN_EXT,
        "address_index": 0,
        "chains": ["ronin", "ethereum"],
        "note": "Uses Ethereum derivation but Ronin chain RPC"
    },
    "Ledger Live (Ethereum)": {
        "derivation": "bip44",
        "coin": Bip44Coins.ETHEREUM,
        "coin_type": COIN_TYPES["ethereum"],
        "account": 0,
        "change": Bip44Changes.CHAIN_EXT,
        "address_index": 0,
        "chains": ["ethereum", "bsc", "polygon"],
        "note": "Standard BIP44 Ethereum"
    },
}

BITCOIN_PLATFORMS = {
    "Trust Wallet (BTC)": {
        "derivation": "bip44",
        "coin": Bip44Coins.BITCOIN,
        "coin_type": COIN_TYPES["bitcoin"],
        "account": 0,
        "change": Bip44Changes.CHAIN_EXT,
        "address_index": 0,
        "chains": ["bitcoin"],
        "note": "Native BTC: m/44'/0'/0'/0/0"
    },
    "Ledger Live (BTC Native)": {
        "derivation": "bip84",
        "coin": Bip84Coins.BITCOIN,
        "coin_type": COIN_TYPES["bitcoin"],
        "account": 0,
        "change": Bip44Changes.CHAIN_EXT,
        "address_index": 0,
        "chains": ["bitcoin"],
        "note": "Native SegWit (bc1): m/84'/0'/0'/0/0"
    },
}

# Token contracts per chain (rebuilt from the shared table in dict form)
TOKEN_CONTRACTS = {
    chain: {symbol: addr for symbol, addr in tokens}
    for chain, tokens in _SHARED_TOKEN_CONTRACTS.items()
}

ERC20_ABI = [
    {"constant": True, "inputs": [{"name": "_owner", "type": "address"}], "name": "balanceOf", "outputs": [{"name": "balance", "type": "uint256"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "decimals", "outputs": [{"name": "", "type": "uint8"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "symbol", "outputs": [{"name": "", "type": "string"}], "type": "function"},
]


@dataclass
class WalletResult:
    """Single balance check result."""
    seed_phrase: str  # Full seed phrase
    platform: str
    derivation_path: str
    address: str
    chain: str
    balance_native: float
    balance_usd: Optional[float]
    error: Optional[str] = None
    token_symbol: Optional[str] = None  # For token balances (USDT, USDC, etc.)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        # Convert None to empty string for CSV
        for k, v in d.items():
            if v is None:
                d[k] = ""
        return d


@dataclass
class SeedPhraseSummary:
    """Summary for a single seed phrase."""
    seed_phrase_prefix: str
    total_addresses_checked: int
    addresses_with_balance: int
    total_usd_value: float
    balances: List[WalletResult]


class WalletChecker:
    """
    Wallet balance checker class.
    
    Usage:
        checker = WalletChecker()
        results = checker.check_seed_phrase("your seed phrase here")
        checker.save_results(results, "my_balances.csv")
        
        # Or check multiple
        summaries = checker.check_seed_phrases(["phrase1", "phrase2"])
    """
    
    def __init__(
        self,
        rpc_endpoints: Optional[Dict[str, str]] = None,
        request_timeout: Tuple[int, int] = (10, 30),
        include_tokens: bool = True,
        verbose: bool = False
    ):
        """
        Initialize the wallet checker.
        
        Args:
            rpc_endpoints: Custom RPC endpoints dict (chain -> URL)
            request_timeout: (connect_timeout, read_timeout) for Web3
            include_tokens: Whether to check ERC-20 token balances
            verbose: Print progress to console
        """
        self.rpc_endpoints = rpc_endpoints or DEFAULT_RPC_ENDPOINTS
        self.request_timeout = request_timeout
        self.include_tokens = include_tokens
        self.verbose = verbose
        self._web3_cache: Dict[str, Web3] = {}
        self._prices: Optional[Dict[str, float]] = None
    
    def _log(self, msg: str):
        if self.verbose:
            print(msg)
    
    def _get_web3(self, chain: str) -> Optional[Web3]:
        """Get or create Web3 instance for chain (cached)."""
        if chain in self._web3_cache:
            return self._web3_cache[chain]
        
        rpc = self.rpc_endpoints.get(chain)
        if not rpc:
            return None
        
        try:
            w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": self.request_timeout}))
            w3.eth.block_number  # Test connection
            if chain in ["polygon", "bsc", "gnosis"]:
                w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
            self._web3_cache[chain] = w3
            return w3
        except Exception:
            return None
    
    def _fetch_prices(self) -> Dict[str, float]:
        """Fetch current USD prices for every asset we may hold.

        Returns a dict of asset symbol -> USD price. Only includes assets
        whose price was successfully fetched; callers must treat a missing
        symbol as "no price available" rather than zero.
        """
        if self._prices is not None:
            return self._prices
        ids = sorted(set(PRICE_IDS.values()))
        prices: Dict[str, float] = {}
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
        except Exception:
            pass
        self._prices = prices or None
        return prices
    
    @staticmethod
    def _validate_mnemonic(mnemonic: str) -> bool:
        """Validate BIP39 mnemonic."""
        try:
            validator = Bip39MnemonicValidator()
            return validator.IsValid(mnemonic)
        except Exception:
            return False
    
    @staticmethod
    def _derive_address_bip44(seed: bytes, coin: Bip44Coins, coin_type: int, account: int, 
                               change: Bip44Changes, address_index: int) -> Tuple[str, str]:
        bip44_ctx = Bip44.FromSeed(seed, coin)
        bip44_acc = bip44_ctx.Purpose().Coin().Account(account).Change(change).AddressIndex(address_index)
        address = bip44_acc.PublicKey().ToAddress()
        path = f"m/44'/{coin_type}'/{account}'/{change.value}/{address_index}"
        return address, path
    
    @staticmethod
    def _derive_address_bip84(seed: bytes, coin: Bip84Coins, coin_type: int, account: int,
                               change: Bip44Changes, address_index: int) -> Tuple[str, str]:
        bip84_ctx = Bip84.FromSeed(seed, coin)
        bip84_acc = bip84_ctx.Purpose().Coin().Account(account).Change(change).AddressIndex(address_index)
        address = bip84_acc.PublicKey().ToAddress()
        path = f"m/84'/{coin_type}'/{account}'/{change.value}/{address_index}"
        return address, path
    
    def _derive_address(self, platform_config: Dict, seed: bytes) -> Tuple[str, str]:
        """Derive address based on platform configuration."""
        derivation = platform_config["derivation"]
        coin = platform_config["coin"]
        coin_type = platform_config.get("coin_type", coin.value)
        account = platform_config["account"]
        change = platform_config["change"]
        address_index = platform_config["address_index"]
        
        if derivation == "bip44":
            return self._derive_address_bip44(seed, coin, coin_type, account, change, address_index)
        elif derivation == "bip84":
            return self._derive_address_bip84(seed, coin, coin_type, account, change, address_index)
        else:
            raise ValueError(f"Unknown derivation: {derivation}")
    
    @staticmethod
    def _get_balance(w3: Web3, address: str) -> Optional[float]:
        """Get native token balance (ETH/BNB/MATIC/etc).

        Returns None when the balance could not be fetched (network/RPC
        failure), so a failed check is never mistaken for a zero balance.
        """
        try:
            balance_wei = w3.eth.get_balance(Web3.to_checksum_address(address))
            balance_eth = w3.from_wei(balance_wei, "ether")
            return float(balance_eth)
        except Exception:
            return None
    
    def _get_token_balances(self, w3: Web3, address: str, chain: str) -> Dict[str, float]:
        """Get ERC-20 token balances for address on chain."""
        if not self.include_tokens:
            return {}
        
        balances = {}
        chain_tokens = TOKEN_CONTRACTS.get(chain, {})
        
        for symbol, contract_addr in chain_tokens.items():
            try:
                contract = w3.eth.contract(address=Web3.to_checksum_address(contract_addr), abi=ERC20_ABI)
                bal = contract.functions.balanceOf(Web3.to_checksum_address(address)).call()
                decimals = contract.functions.decimals().call()
                balances[symbol] = bal / (10 ** decimals)
            except Exception:
                balances[symbol] = 0.0
        
        return balances
    
    @staticmethod
    def _get_btc_balance(address: str) -> Optional[float]:
        """Get BTC balance using blockstream.info API.

        Returns None when the balance could not be fetched.
        """
        try:
            resp = requests.get(f"https://blockstream.info/api/address/{address}", timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                funded = data.get("chain_stats", {}).get("funded_txo_sum", 0)
                spent = data.get("chain_stats", {}).get("spent_txo_sum", 0)
                balance_sats = funded - spent
                return balance_sats / 1e8
        except Exception:
            pass
        return None
    
    def check_seed_phrase(self, seed_phrase: str) -> SeedPhraseSummary:
        """
        Check all balances for a single seed phrase.
        
        Args:
            seed_phrase: BIP39 mnemonic (12 or 24 words)
            
        Returns:
            SeedPhraseSummary with all balances found
        """
        prefix = seed_phrase[:10] + "..."
        self._log(f"\nChecking seed phrase: {prefix}")
        
        if not self._validate_mnemonic(seed_phrase):
            result = WalletResult(
                seed_phrase=seed_phrase,
                platform="INVALID",
                derivation_path="",
                address="",
                chain="",
                balance_native=None,
                balance_usd=None,
                error="Invalid BIP39 mnemonic"
            )
            return SeedPhraseSummary(prefix, 1, 0, 0.0, [result])
        
        prices = self._fetch_prices()
        seed = Bip39SeedGenerator(seed_phrase).Generate()
        results: List[WalletResult] = []
        
        # Check EVM platforms
        for platform_name, config in WALLET_PLATFORMS.items():
            address, path = self._derive_address(config, seed)
            
            for chain in config["chains"]:
                w3 = self._get_web3(chain)
                if not w3:
                    results.append(WalletResult(
                        seed_phrase=seed_phrase,
                        platform=platform_name,
                        derivation_path=path,
                        address=address,
                        chain=chain,
                        balance_native=None,
                        balance_usd=None,
                        error=f"No RPC for {chain}"
                    ))
                    continue
                
                # Native balance — priced under the chain's native symbol.
                balance_native = self._get_balance(w3, address)
                if balance_native is None:
                    balance_usd = None
                else:
                    native_symbol = NATIVE_PRICES.get(chain, "ETH")
                    native_price = prices.get(native_symbol)
                    balance_usd = balance_native * native_price if native_price else None
                
                results.append(WalletResult(
                    seed_phrase=seed_phrase,
                    platform=platform_name,
                    derivation_path=path,
                    address=address,
                    chain=chain,
                    balance_native=balance_native,
                    balance_usd=balance_usd,
                    error=None
                ))
                
                # Token balances
                token_balances = self._get_token_balances(w3, address, chain)
                for token, token_bal in token_balances.items():
                    if token_bal > 0:
                        token_usd = token_bal * prices[token] if token in prices else None
                        results.append(WalletResult(
                            seed_phrase=seed_phrase,
                            platform=f"{platform_name} ({token})",
                            derivation_path=path,
                            address=address,
                            chain=chain,
                            balance_native=token_bal,
                            balance_usd=token_usd,
                            error=None,
                            token_symbol=token
                        ))
        
        # Check Bitcoin platforms
        for platform_name, config in BITCOIN_PLATFORMS.items():
            address, path = self._derive_address(config, seed)
            balance_btc = self._get_btc_balance(address)
            if balance_btc is None:
                balance_usd = None
            else:
                btc_price = prices.get("BTC")
                balance_usd = balance_btc * btc_price if btc_price else None
            
            results.append(WalletResult(
                seed_phrase=seed_phrase,
                platform=platform_name,
                derivation_path=path,
                address=address,
                chain="bitcoin",
                balance_native=balance_btc,
                balance_usd=balance_usd,
                error=None
            ))
        
        # Calculate summary
        non_zero = [r for r in results if (r.balance_native or 0) > 0 and not r.error]
        total_usd = sum(r.balance_usd or 0 for r in non_zero)
        
        self._log(f"  Found {len(non_zero)} address(es) with balance, total ${total_usd:,.2f}")
        
        return SeedPhraseSummary(
            seed_phrase_prefix=prefix,
            total_addresses_checked=len(results),
            addresses_with_balance=len(non_zero),
            total_usd_value=total_usd,
            balances=results
        )
    
    def check_seed_phrases(self, seed_phrases: List[str]) -> List[SeedPhraseSummary]:
        """
        Check multiple seed phrases.
        
        Args:
            seed_phrases: List of BIP39 mnemonics
            
        Returns:
            List of SeedPhraseSummary objects
        """
        self._fetch_prices()  # Fetch once for all
        summaries = []
        
        for i, phrase in enumerate(seed_phrases, 1):
            self._log(f"\n[{i}/{len(seed_phrases)}] Processing...")
            summary = self.check_seed_phrase(phrase)
            summaries.append(summary)
        
        return summaries
    
    def save_results(self, summaries: List[SeedPhraseSummary], filepath: str, format: str = "csv") -> str:
        """
        Save results to file.
        
        Args:
            summaries: List of SeedPhraseSummary from check_seed_phrases()
            filepath: Output file path
            format: "csv" or "json"
            
        Returns:
            Path to saved file
        """
        all_results = []
        for summary in summaries:
            all_results.extend(summary.balances)
        
        if format == "csv":
            fieldnames = [
                "seed_phrase", "platform", "derivation_path", "address",
                "chain", "balance_native", "balance_usd", "error", "token_symbol"
            ]
            with open(filepath, 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                for r in all_results:
                    writer.writerow(r.to_dict())
        
        elif format == "json":
            data = {
                "summaries": [
                    {
                        "seed_phrase_prefix": s.seed_phrase_prefix,
                        "total_addresses_checked": s.total_addresses_checked,
                        "addresses_with_balance": s.addresses_with_balance,
                        "total_usd_value": s.total_usd_value,
                        "balances": [r.to_dict() for r in s.balances]
                    }
                    for s in summaries
                ]
            }
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
        
        else:
            raise ValueError(f"Unknown format: {format}")
        
        self._log(f"\nSaved {len(all_results)} rows to {filepath}")
        return filepath
    
    def get_balances_only(self, summaries: List[SeedPhraseSummary], min_usd: float = 0.01) -> List[WalletResult]:
        """
        Filter results to only show addresses with balance above threshold.
        
        Args:
            summaries: List of SeedPhraseSummary
            min_usd: Minimum USD value to include
            
        Returns:
            Filtered list of WalletResult with balances
        """
        all_results = []
        for summary in summaries:
            all_results.extend(summary.balances)
        
        return [
            r for r in all_results
            if (r.balance_native or 0) > 0 and not r.error and (r.balance_usd or 0) >= min_usd
        ]
    
    def print_summary(self, summaries: List[SeedPhraseSummary]):
        """Print human-readable summary to console."""
        print("\n" + "=" * 60)
        print("WALLET BALANCE CHECK SUMMARY")
        print("=" * 60)
        
        total_usd = 0.0
        total_with_balance = 0
        
        for summary in summaries:
            print(f"\nSeed: {summary.seed_phrase_prefix}")
            print(f"  Addresses checked: {summary.total_addresses_checked}")
            print(f"  With balance: {summary.addresses_with_balance}")
            print(f"  Total value: ${summary.total_usd_value:,.2f}")
            
            total_usd += summary.total_usd_value
            total_with_balance += summary.addresses_with_balance
            
            # Show non-zero balances
            for r in summary.balances:
                if (r.balance_native or 0) > 0 and not r.error:
                    token_info = f" ({r.token_symbol})" if r.token_symbol else ""
                    usd_str = f" = ${r.balance_usd:,.2f}" if r.balance_usd else ""
                    print(f"    {r.platform}{token_info} | {r.chain} | {r.address}")
                    print(f"      {r.balance_native:.6f}{usd_str}")
        
        print(f"\n{'=' * 60}")
        print(f"GRAND TOTAL: ${total_usd:,.2f} across {total_with_balance} addresses")
        print("=" * 60)


# Convenience function for quick one-liner usage
def quick_check(seed_phrase: str, verbose: bool = True) -> SeedPhraseSummary:
    """Quick check a single seed phrase."""
    checker = WalletChecker(verbose=verbose)
    return checker.check_seed_phrase(seed_phrase)


if __name__ == "__main__":
    # Demo usage
    import sys
    
    if len(sys.argv) > 1:
        # Check seed phrase from command line
        phrase = " ".join(sys.argv[1:])
        checker = WalletChecker(verbose=True)
        summary = checker.check_seed_phrase(phrase)
        checker.print_summary([summary])
        checker.save_results([summary], "wallet_balances.csv")
    else:
        print("Usage: python wallet_checker_class.py 'your seed phrase here'")
        print("   or import WalletChecker in your code")