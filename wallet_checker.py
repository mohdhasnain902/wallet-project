#!/usr/bin/env python3
"""
Wallet Seed Phrase Checker
Reads seed phrases from CSV, derives addresses for multiple wallet platforms,
checks balances on relevant chains, saves results to output CSV.
"""

import csv
import sys
import os
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
from pathlib import Path

# Third-party imports (install: pip install bip-utils web3 eth-account mnemonic python-dotenv)
from bip_utils import (
    Bip39SeedGenerator, Bip39MnemonicValidator, Bip44, Bip44Coins, Bip44Changes,
    Bip84, Bip84Coins, Bip86, Bip86Coins
)
from eth_account import Account
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware
import requests
from dotenv import load_dotenv

load_dotenv()

# Shared chain/token config (same table the Django app uses).
from dashboard.wallet_core import (
    EVM_CHAINS,
    ERC20_ABI,
    NATIVE_PRICES,
    PRICE_IDS,
    TOKEN_CONTRACTS as _SHARED_TOKEN_CONTRACTS,
)

load_dotenv()

# ─── Configuration ───
INPUT_CSV = "seed_phrases.csv"
OUTPUT_CSV = "wallet_balances.csv"

# RPC endpoints (add your own API keys for production - get free keys from Alchemy, Infura, QuickNode, etc.)
# Using reliable public RPC endpoints (BlastAPI, drpc, Ankr, etc.)
RPC_ENDPOINTS = {
    chain: os.getenv(cfg["env"], cfg["rpc"]) for chain, cfg in EVM_CHAINS.items()
}

# Native asset per EVM chain, used to price native balance rows.
# (Imported from wallet_core; kept here for readability.)
NATIVE_PRICES = NATIVE_PRICES

# Token contracts per chain, rebuilt from the shared table in dict form.
TOKEN_CONTRACTS = {
    chain: {symbol: addr for symbol, addr in tokens}
    for chain, tokens in _SHARED_TOKEN_CONTRACTS.items()
}

# Coin type names for display
COIN_TYPE_NAMES = {
    60: "ETHEREUM",
    0: "BITCOIN",
    1: "BITCOIN_TESTNET",
    60: "ETHEREUM",
}

# BIP44 Coin Types (from SLIP-44)
# https://github.com/satoshilabs/slips/blob/master/slip-0044.md
COIN_TYPES = {
    "ethereum": 60,
    "bitcoin": 0,
    "bitcoin_testnet": 1,
}

# Chain IDs for reference
CHAIN_IDS = {
    "ethereum": 1, "bsc": 56, "polygon": 137, "arbitrum": 42161,
    "optimism": 10, "avalanche": 43114, "ronin": 2020, "base": 8453,
    "gnosis": 100, "fantom": 250,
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

# Also check Bitcoin addresses if needed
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


@dataclass
class WalletResult:
    seed_phrase: str
    platform: str
    derivation_path: str
    address: str
    chain: str
    balance_wei: int
    balance_eth: float
    balance_usd: Optional[float]
    error: Optional[str] = None


def validate_mnemonic(mnemonic: str) -> bool:
    """Validate BIP39 mnemonic."""
    try:
        validator = Bip39MnemonicValidator()
        return validator.IsValid(mnemonic)
    except Exception:
        return False


def derive_address_bip44(seed: bytes, coin: Bip44Coins, coin_type: int, account: int, change: Bip44Changes, address_index: int) -> Tuple[str, str]:
    """Derive address using BIP44."""
    bip44_ctx = Bip44.FromSeed(seed, coin)
    bip44_acc = bip44_ctx.Purpose().Coin().Account(account).Change(change).AddressIndex(address_index)
    address = bip44_acc.PublicKey().ToAddress()
    path = f"m/44'/{coin_type}'/{account}'/{change.value}/{address_index}"
    return address, path


def derive_address_bip84(seed: bytes, coin: Bip84Coins, coin_type: int, account: int, change: Bip44Changes, address_index: int) -> Tuple[str, str]:
    """Derive address using BIP84 (Native SegWit)."""
    bip84_ctx = Bip84.FromSeed(seed, coin)
    bip84_acc = bip84_ctx.Purpose().Coin().Account(account).Change(change).AddressIndex(address_index)
    address = bip84_acc.PublicKey().ToAddress()
    path = f"m/84'/{coin_type}'/{account}'/{change.value}/{address_index}"
    return address, path


def derive_address(platform_config: Dict, seed: bytes) -> Tuple[str, str]:
    """Derive address based on platform configuration."""
    derivation = platform_config["derivation"]
    coin = platform_config["coin"]
    coin_type = platform_config.get("coin_type", coin.value)  # fallback to enum value if not specified
    account = platform_config["account"]
    change = platform_config["change"]
    address_index = platform_config["address_index"]

    if derivation == "bip44":
        return derive_address_bip44(seed, coin, coin_type, account, change, address_index)
    elif derivation == "bip84":
        return derive_address_bip84(seed, coin, coin_type, account, change, address_index)
    else:
        raise ValueError(f"Unknown derivation: {derivation}")


def get_web3(chain: str) -> Optional[Web3]:
    """Get Web3 instance for chain."""
    rpc = RPC_ENDPOINTS.get(chain)
    if not rpc:
        return None
    try:
        # Generous timeouts for public RPCs
        w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": (10, 30)}))
        # Quick connection test with a simple call
        w3.eth.block_number
        if chain in ["polygon", "bsc", "gnosis"]:
            w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
        return w3
    except Exception:
        return None


def get_balance(w3: Web3, address: str) -> Optional[float]:
    """Get native balance in the chain's native unit.

    Returns None when the balance could not be fetched (network/RPC failure),
    so a failed check is never mistaken for a zero balance.
    """
    try:
        balance_wei = w3.eth.get_balance(Web3.to_checksum_address(address))
        balance_native = w3.from_wei(balance_wei, "ether")
        return float(balance_native)
    except Exception:
        return None


def get_token_balances(w3: Web3, address: str, chain: str) -> Dict[str, float]:
    """Get ERC-20 token balances (common tokens only)."""
    balances = {}
    chain_tokens = TOKEN_CONTRACTS.get(chain, {})
    for symbol, contract_addr in chain_tokens.items():
        try:
            contract = w3.eth.contract(address=Web3.to_checksum_address(contract_addr), abi=ERC20_ABI)
            bal = contract.functions.balanceOf(Web3.to_checksum_address(address)).call()
            decimals = contract.functions.decimals().call()
            balances[symbol] = bal / (10 ** decimals)
        except Exception:
            balances[symbol] = None
    return balances


def get_btc_balance(address: str) -> Optional[float]:
    """Get BTC balance using blockstream API.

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


def get_prices() -> Dict[str, float]:
    """Fetch current USD prices for every asset we may hold."""
    prices = {}
    try:
        ids = sorted(set(PRICE_IDS.values()))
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
    return prices


def _token_usd(symbol: str, amount: float, prices: Dict[str, float]) -> Optional[float]:
    """USD value of a token balance, or None when no price is available."""
    price = prices.get(symbol)
    return amount * price if price else None


def process_seed_phrase(seed_phrase: str, prices: Dict[str, float]) -> List[WalletResult]:
    """Process a single seed phrase across all platforms and chains."""
    results = []

    if not validate_mnemonic(seed_phrase):
        results.append(WalletResult(
            seed_phrase=seed_phrase[:10] + "...",
            platform="INVALID",
            derivation_path="",
            address="",
            chain="",
            balance_wei=0,
            balance_eth=0.0,
            balance_usd=0.0,
            error="Invalid BIP39 mnemonic"
        ))
        return results

    seed = Bip39SeedGenerator(seed_phrase).Generate()

    # Check Ethereum-compatible platforms
    for platform_name, config in WALLET_PLATFORMS.items():
        address, path = derive_address(config, seed)

        for chain in config["chains"]:
            w3 = get_web3(chain)
            if not w3:
                results.append(WalletResult(
                    seed_phrase=seed_phrase[:10] + "...",
                    platform=platform_name,
                    derivation_path=path,
                    address=address,
                    chain=chain,
                    balance_wei=0,
                    balance_eth=0.0,
                    balance_usd=0.0,
                    error=f"No RPC for {chain}"
                ))
                continue

            balance_native = get_balance(w3, address)
            if balance_native is None:
                balance_usd = None
                error = f"Balance check failed for {chain}"
            else:
                native_symbol = NATIVE_PRICES.get(chain, "ETH")
                native_price = prices.get(native_symbol)
                balance_usd = balance_native * native_price if native_price else None
                error = None

            # Also get token balances for major chains
            token_balances = get_token_balances(w3, address, chain) if chain in ["ethereum", "bsc", "polygon", "arbitrum", "optimism", "avalanche", "ronin", "base"] else {}

            results.append(WalletResult(
                seed_phrase=seed_phrase[:10] + "...",
                platform=platform_name,
                derivation_path=path,
                address=address,
                chain=chain,
                balance_wei=0,
                balance_eth=balance_native or 0.0,
                balance_usd=balance_usd,
                error=error
            ))

            # Add token balances as separate rows
            for token, token_bal in token_balances.items():
                if token_bal is None:
                    results.append(WalletResult(
                        seed_phrase=seed_phrase[:10] + "...",
                        platform=f"{platform_name} ({token})",
                        derivation_path=path,
                        address=address,
                        chain=chain,
                        balance_wei=0,
                        balance_eth=0.0,
                        balance_usd=None,
                        error=f"{token} balance check failed on {chain}"
                    ))
                elif token_bal > 0:
                    results.append(WalletResult(
                        seed_phrase=seed_phrase[:10] + "...",
                        platform=f"{platform_name} ({token})",
                        derivation_path=path,
                        address=address,
                        chain=chain,
                        balance_wei=0,
                        balance_eth=token_bal,
                        balance_usd=_token_usd(token, token_bal, prices),
                        error=None
                    ))

    # Check Bitcoin platforms
    for platform_name, config in BITCOIN_PLATFORMS.items():
        address, path = derive_address(config, seed)
        balance_btc = get_btc_balance(address)
        if balance_btc is None:
            balance_usd = None
        else:
            btc_price = prices.get("BTC")
            balance_usd = balance_btc * btc_price if btc_price else None

        results.append(WalletResult(
            seed_phrase=seed_phrase[:10] + "...",
            platform=platform_name,
            derivation_path=path,
            address=address,
            chain="bitcoin",
            balance_wei=0,
            balance_eth=balance_btc or 0.0,
            balance_usd=balance_usd,
            error=None if balance_btc is not None else "Balance check failed for bitcoin"
        ))

    return results


def read_seed_phrases(csv_path: str) -> List[str]:
    """Read seed phrases from CSV. Expects column 'seed_phrase' or 'mnemonic' or first column."""
    phrases = []
    with open(csv_path, 'r', newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        # Find the seed phrase column
        seed_col = None
        for col in ['seed_phrase', 'mnemonic', 'seed phrase', 'phrase', 'mnemonics']:
            if col in fieldnames:
                seed_col = col
                break
        if not seed_col and fieldnames:
            seed_col = fieldnames[0]  # Use first column

        for row in reader:
            phrase = row.get(seed_col, "").strip()
            if phrase:
                phrases.append(phrase)
    return phrases


def write_results(results: List[WalletResult], csv_path: str):
    """Write results to CSV."""
    fieldnames = [
        "seed_phrase_prefix", "platform", "derivation_path", "address",
        "chain", "balance_native", "balance_usd", "error"
    ]
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in results:
            writer.writerow({
                "seed_phrase_prefix": r.seed_phrase,
                "platform": r.platform,
                "derivation_path": r.derivation_path,
                "address": r.address,
                "chain": r.chain,
                "balance_native": r.balance_eth,
                "balance_usd": r.balance_usd if r.balance_usd else "",
                "error": r.error if r.error else ""
            })


def main():
    print("=" * 60)
    print("Wallet Seed Phrase Balance Checker")
    print("=" * 60)

    # Check input file
    if not Path(INPUT_CSV).exists():
        print(f"\nInput file '{INPUT_CSV}' not found.")
        print("Create a CSV with a 'seed_phrase' column (or 'mnemonic').")
        print("Example:")
        print("  seed_phrase")
        print("  \"word1 word2 word3 ... word12\"")
        print("  \"word1 word2 word3 ... word24\"")
        return

    # Read seed phrases
    print(f"\nReading seed phrases from {INPUT_CSV}...")
    seed_phrases = read_seed_phrases(INPUT_CSV)
    print(f"Found {len(seed_phrases)} seed phrase(s)")

    if not seed_phrases:
        print("No valid seed phrases found.")
        return

    # Fetch prices
    print("\nFetching current prices...")
    prices = get_prices()
    if not prices:
        print("  WARNING: price feed unavailable; USD values will be blank.")
    for symbol in ("ETH", "BTC", "BNB", "SOL", "TRX"):
        if symbol in prices:
            print(f"  {symbol}: ${prices[symbol]:,.2f}")

    # Process each seed phrase
    all_results = []
    for i, phrase in enumerate(seed_phrases, 1):
        print(f"\n[{i}/{len(seed_phrases)}] Processing seed phrase...")
        results = process_seed_phrase(phrase, prices)
        all_results.extend(results)

        # Show summary for this phrase
        non_zero = [r for r in results if (r.balance_eth or 0) > 0 and not r.error]
        if non_zero:
            print(f"  Found {len(non_zero)} address(es) with balance:")
            for r in non_zero:
                usd_str = f" (${r.balance_usd:,.2f})" if r.balance_usd else ""
                print(f"    {r.platform} | {r.chain} | {r.address} | {r.balance_eth:.6f}{usd_str}")
        else:
            print(f"  No balances found")

    # Write output
    print(f"\nWriting results to {OUTPUT_CSV}...")
    write_results(all_results, OUTPUT_CSV)
    print(f"Done! {len(all_results)} rows written.")

    # Summary
    with_balance = [r for r in all_results if (r.balance_eth or 0) > 0 and not r.error]
    total_usd = sum(r.balance_usd or 0 for r in with_balance)
    print(f"\nSummary:")
    print(f"  Total addresses checked: {len(all_results)}")
    print(f"  Addresses with balance: {len(with_balance)}")
    print(f"  Total estimated value: ${total_usd:,.2f}")


if __name__ == "__main__":
    main()