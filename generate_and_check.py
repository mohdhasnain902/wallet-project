#!/usr/bin/env python3
"""
Generate seed phrases and immediately check their balances.
APPENDS to CSV files (never overwrites). Saves full seed phrase in every row.
"""

import csv
import os
import sys
from pathlib import Path

# Make the project root importable regardless of where the script is run from.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from wallet_checker_class import WalletChecker
from mnemonic import Mnemonic


def generate_seed_phrase() -> str:
    """Generate a single BIP39 English seed phrase.

    Alternates between 12-word (128-bit) and 24-word (256-bit) entropy.
    """
    mnemo = Mnemonic("english")
    entropy = os.urandom(16 if generate_seed_phrase.counter % 2 == 0 else 32)
    generate_seed_phrase.counter += 1
    return mnemo.to_mnemonic(entropy)


# Alternating entropy size for consecutive generations.
generate_seed_phrase.counter = 0


def append_seeds_csv(filepath: str, phrases: list):
    """Append seed phrases to CSV (create with header if not exists)."""
    file_exists = Path(filepath).exists()
    with open(filepath, 'a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(['index', 'seed_phrase'])
        # Find next index
        start_idx = 1
        if file_exists:
            with open(filepath, 'r') as rf:
                start_idx = sum(1 for _ in rf)  # count lines (includes header)
        for i, phrase in enumerate(phrases, start_idx):
            writer.writerow([i, phrase])
    print(f"Appended {len(phrases)} phrases to {filepath}")


def append_results_csv(filepath: str, summaries):
    """Append all balance results to CSV (create with header if not exists)."""
    file_exists = Path(filepath).exists()
    fieldnames = [
        "seed_phrase", "platform", "derivation_path", "address",
        "chain", "balance_native", "balance_usd", "error", "token_symbol"
    ]
    with open(filepath, 'a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        for summary in summaries:
            for r in summary.balances:
                writer.writerow(r.to_dict())
    total_rows = sum(len(s.balances) for s in summaries)
    print(f"Appended {total_rows} balance rows to {filepath}")


def append_funded_csv(filepath: str, summaries, min_usd: float):
    """Append only funded addresses to CSV."""
    file_exists = Path(filepath).exists()
    fieldnames = [
        "seed_phrase", "platform", "derivation_path", "address",
        "chain", "balance_native", "balance_usd", "error", "token_symbol"
    ]
    with open(filepath, 'a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        for summary in summaries:
            for r in summary.balances:
                if (r.balance_native or 0) > 0 and not r.error and (r.balance_usd or 0) >= min_usd:
                    writer.writerow(r.to_dict())


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Generate seed phrases and check balances (appends to CSV)")
    parser.add_argument('-n', '--count', type=int, default=10, 
                        help='Number of phrases to generate and check (default: 10)')
    parser.add_argument('-o', '--output', type=str, default='checked_balances.csv',
                        help='Output CSV file for all balance results (default: checked_balances.csv)')
    parser.add_argument('--save-seeds', type=str, default='generated_seeds.csv',
                        help='Save generated seed phrases to this CSV file (default: generated_seeds.csv)')
    parser.add_argument('--min-usd', type=float, default=0.01,
                        help='Minimum USD to show in summary (default: 0.01)')
    parser.add_argument('--quiet', action='store_true', help='Suppress per-phrase progress')
    parser.add_argument('--no-seeds-file', action='store_true',
                        help='Do not save separate seeds file')
    parser.add_argument('--restrict-permissions', action='store_true', default=True,
                        help='Set 0600 on output files containing seed phrases (default)')
    
    args = parser.parse_args()

    def _restrict(path):
        """Tighten file permissions on outputs that contain seed phrases."""
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    
    # Initialize checker
    checker = WalletChecker(verbose=not args.quiet)
    
    # Generate and check each phrase
    print(f"Generating and checking {args.count} seed phrases...")
    print("=" * 60)
    
    all_summaries = []
    generated_phrases = []
    
    for i in range(args.count):
        phrase = generate_seed_phrase()
        generated_phrases.append(phrase)
        
        if not args.quiet or (i + 1) % 5 == 0:
            print(f"[{i+1}/{args.count}] Checking: {phrase[:30]}...")
        
        summary = checker.check_seed_phrase(phrase)
        all_summaries.append(summary)
        
        # Show if found any balance
        if summary.addresses_with_balance > 0:
            print(f"  *** FOUND BALANCE: ${summary.total_usd_value:,.2f} ***")
            for r in summary.balances:
                if (r.balance_native or 0) > 0 and not r.error:
                    token_info = f" ({r.token_symbol})" if r.token_symbol else ""
                    print(f"      {r.platform}{token_info} | {r.chain} | {r.address} | ${r.balance_usd:,.2f}")
    
    # Save generated seeds (append)
    if not args.no_seeds_file:
        append_seeds_csv(args.save_seeds, generated_phrases)
        _restrict(args.save_seeds)
    
    # Save ALL balance results (append)
    append_results_csv(args.output, all_summaries)
    _restrict(args.output)
    
    # Also save funded addresses only (append)
    funded_file = args.output.replace('.csv', '_funded.csv')
    append_funded_csv(funded_file, all_summaries, args.min_usd)
    _restrict(funded_file)
    print(f"Appended funded addresses to {funded_file}")
    
    # Final summary
    total_checked = sum(s.total_addresses_checked for s in all_summaries)
    total_with_balance = sum(s.addresses_with_balance for s in all_summaries)
    total_usd = sum(s.total_usd_value for s in all_summaries)
    
    print("\n" + "=" * 60)
    print(f"COMPLETE: {args.count} phrases, {total_checked} addresses checked")
    print(f"Addresses with balance: {total_with_balance}")
    print(f"Total value found: ${total_usd:,.2f}")
    print("=" * 60)


if __name__ == "__main__":
    main()