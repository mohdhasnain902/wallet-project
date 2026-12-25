# Wallet Seed Phrase Balance Checker

Checks multiple wallet platforms (MetaMask, Trust Wallet, Ronin Wallet, etc.) against a seed phrase and reports balances across all supported chains.

## Supported Wallet Platforms

| Platform | Derivation Path | Chains Checked |
|----------|----------------|----------------|
| MetaMask | m/44'/60'/0'/0/0 | Ethereum, BSC, Polygon, Arbitrum, Optimism, Avalanche, Base, Gnosis, Fantom |
| Trust Wallet | m/44'/60'/0'/0/0 | Same as MetaMask |
| Coinbase Wallet | m/44'/60'/0'/0/0 | Same as MetaMask |
| Rainbow Wallet | m/44'/60'/0'/0/0 | Same as MetaMask |
| Phantom (Ethereum) | m/44'/60'/0'/0/0 | Same as MetaMask |
| Ronin Wallet | m/44'/60'/0'/0/0 | Ronin, Ethereum |
| Ledger Live (Ethereum) | m/44'/60'/0'/0/0 | Same as MetaMask |
| MetaMask (Account 2) | m/44'/60'/1'/0/0 | Same as MetaMask |
| MetaMask (Account 3) | m/44'/60'/2'/0/0 | Same as MetaMask |
| Trust Wallet (BTC) | m/44'/0'/0'/0/0 | Bitcoin |
| Ledger Live (BTC Native) | m/84'/0'/0'/0/0 | Bitcoin (bc1...) |
| Ledger Live (BTC Nested) | m/49'/0'/0'/0/0 | Bitcoin (3...) |
| Ledger Live (BTC Legacy) | m/44'/0'/0'/0/0 | Bitcoin (1...) |

## Installation

```bash
cd /mnt/data/Hermes/wallet\ project
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your RPC endpoints (optional - uses public RPCs by default)
```

## Usage

1. Create `seed_phrases.csv` with a `seed_phrase` column (see example)
2. Run: `python wallet_checker.py`
3. Results saved to `wallet_balances.csv`

## Input CSV Format

```csv
seed_phrase
"word1 word2 word3 ... word12"
"word1 word2 word3 ... word24"
```

Supports column names: `seed_phrase`, `mnemonic`, `seed phrase`, `phrase`, or first column.

## Output CSV Format

| Column | Description |
|--------|-------------|
| seed_phrase_prefix | First 10 chars of seed phrase (for identification) |
| platform | Wallet platform name |
| derivation_path | BIP44/84/49 derivation path used |
| address | Derived address |
| chain | Blockchain checked |
| balance_native | Balance in native token (ETH/BTC) |
| balance_usd | Estimated USD value |
| error | Any error encountered |

## Notes

- **Security**: Never share seed phrases. This script runs locally.
- **Rate limits**: Public RPCs have limits. Add your own API keys in `.env` for production use.
- **Token balances**: Checks USDT/USDC/WETH on major EVM chains.
- **BTC**: Uses blockstream.info API (no key needed).
- **Prices**: Fetched from CoinGecko (free, no key needed).

## Adding More Wallets/Chains

Edit `WALLET_PLATFORMS` and `BITCOIN_PLATFORMS` dictionaries in `wallet_checker.py` to add custom derivation paths or chains.

## Testing

The Django dashboard has a 91-test suite covering derivation account indexes, seed/address imports (including watch-only conversion), account expansion, wallet verification, history deduplication and pagination, CSV export/import, authentication/CSRF/XSS, continuous stop/drain behavior, and mocked per-chain RPC/pricing edge cases.

From the project root:

```bash
./venv/bin/python manage.py test dashboard -v 1
```

Live smoke checks (real RPC/price APIs):

```bash
./venv/bin/python manage.py check_wallets
./venv/bin/python manage.py verify_wallets
```