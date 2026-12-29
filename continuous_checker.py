#!/usr/bin/env python3
"""
Continuous seed phrase generator + balance checker.
Appends to TWO CSV files only:
  1. seeds.csv      - seed phrases only
  2. results.csv    - full results: seed_phrase + wallet + chain + balance
Runs forever until interrupted (Ctrl+C) or balance found.
"""

import csv
import os
import sys
import signal
import time
from pathlib import Path

# Make the project root importable regardless of where the script is run from.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from wallet_checker_class import WalletChecker
from mnemonic import Mnemonic


SEEDS_CSV = "seeds.csv"
RESULTS_CSV = "results.csv"


def generate_seed_phrase() -> str:
    """Generate a BIP39 English phrase, alternating 12-word and 24-word."""
    mnemo = Mnemonic("english")
    generate_seed_phrase.counter = getattr(generate_seed_phrase, "counter", 0) + 1
    entropy = os.urandom(16 if generate_seed_phrase.counter % 2 == 1 else 32)
    return mnemo.to_mnemonic(entropy)


def init_csv_files():
    """Create CSV files with headers if they don't exist."""
    # seeds.csv
    if not Path(SEEDS_CSV).exists():
        with open(SEEDS_CSV, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['index', 'seed_phrase'])
        os.chmod(SEEDS_CSV, 0o600)
    
    # results.csv
    if not Path(RESULTS_CSV).exists():
        with open(RESULTS_CSV, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow([
                "seed_phrase", "platform", "derivation_path", "address",
                "chain", "balance_native", "balance_usd", "error", "token_symbol"
            ])
        os.chmod(RESULTS_CSV, 0o600)


def get_next_seed_index():
    """Get next index for seeds.csv"""
    if not Path(SEEDS_CSV).exists():
        return 1
    with open(SEEDS_CSV, 'r') as f:
        return sum(1 for _ in f)  # includes header


def append_seed(index: int, phrase: str):
    with open(SEEDS_CSV, 'a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow([index, phrase])


def append_result(phrase: str, result):
    with open(RESULTS_CSV, 'a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow([
            phrase,
            result.platform,
            result.derivation_path,
            result.address,
            result.chain,
            result.balance_native,
            result.balance_usd if result.balance_usd else "",
            result.error if result.error else "",
            result.token_symbol if result.token_symbol else ""
        ])


def signal_handler(signum, frame):
    print("\n\nInterrupted! Exiting gracefully...")
    sys.exit(0)


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Continuous seed phrase generator + balance checker")
    parser.add_argument('--delay', type=float, default=0.0,
                        help='Delay between phrases in seconds (default: 0)')
    parser.add_argument('--stop-on-balance', action='store_true',
                        help='Stop when any balance > 0 found')
    parser.add_argument('--quiet', action='store_true',
                        help='Only show summary every 10 phrases')
    
    args = parser.parse_args()
    
    # Setup signal handler
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Initialize
    init_csv_files()
    checker = WalletChecker(verbose=False)
    next_index = get_next_seed_index()
    
    print(f"Starting continuous seed phrase checker...")
    print(f"  Seeds file: {SEEDS_CSV}")
    print(f"  Results file: {RESULTS_CSV}")
    print(f"  Stop on balance: {args.stop_on_balance}")
    print(f"  Delay: {args.delay}s")
    print("Press Ctrl+C to stop\n")
    
    phrase_count = 0
    total_checked = 0
    total_with_balance = 0
    total_usd = 0.0
    
    try:
        while True:
            phrase_count += 1
            phrase = generate_seed_phrase()
            
            # Append seed phrase
            append_seed(next_index, phrase)
            next_index += 1
            
            # Check balances
            summary = checker.check_seed_phrase(phrase)
            
            # Append all results
            for r in summary.balances:
                append_result(phrase, r)
            
            # Update totals
            total_checked += summary.total_addresses_checked
            total_with_balance += summary.addresses_with_balance
            total_usd += summary.total_usd_value
            
            # Progress output
            if not args.quiet or phrase_count % 10 == 0:
                if summary.addresses_with_balance > 0:
                    print(f"  *** #{phrase_count} FOUND BALANCE: ${summary.total_usd_value:,.2f} ***")
                    for r in summary.balances:
                        if (r.balance_native or 0) > 0 and not r.error:
                            token = f" ({r.token_symbol})" if r.token_symbol else ""
                            print(f"      {r.platform}{token} | {r.chain} | {r.address} | ${r.balance_usd:,.2f}")
                elif not args.quiet:
                    print(f"  #{phrase_count} {phrase[:40]}... checked: {summary.addresses_with_balance} with balance")
            
            # Print summary every 10 phrases
            if phrase_count % 10 == 0:
                print(f"\n  --- Summary: {phrase_count} phrases, {total_checked} addresses, "
                      f"{total_with_balance} with balance, ${total_usd:,.2f} total ---\n")
            
            # Stop if balance found
            if args.stop_on_balance and summary.addresses_with_balance > 0:
                print(f"\nSTOPPED: Balance found in phrase #{phrase_count}")
                break
            
            if args.delay > 0:
                time.sleep(args.delay)
                
    except KeyboardInterrupt:
        pass
    
    # Final summary
    print(f"\n{'='*60}")
    print(f"FINAL: {phrase_count} phrases, {total_checked} addresses checked")
    print(f"With balance: {total_with_balance}")
    print(f"Total value: ${total_usd:,.2f}")
    print(f"Appended to: {SEEDS_CSV}, {RESULTS_CSV}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()