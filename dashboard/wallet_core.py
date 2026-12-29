"""Shared wallet constants: chains, token contracts, ABIs, price ids.

Single source of truth for both the Django app and the standalone scripts,
so chain config and token addresses cannot drift between implementations.
"""

# EVM chains: env var override for the RPC URL, public default, PoA flag.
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

# Native asset per EVM chain, used to price "native" balance rows.
# Gnosis Chain's native is xDAI (not GLMR, which is Moonbeam).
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

# Display symbol per chain (same as native asset for pricing purposes).
NATIVE_SYMBOLS = dict(NATIVE_PRICES)

# ERC-20 token contracts checked on each EVM chain.
TOKEN_CONTRACTS = {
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
    "base": [
        ("USDC", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"),
        ("USDT", "0xfde4C96c8593536E31F229EA8f37b2ADa2699bb2"),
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
        ("WETH", "0xc9B3A0407E257274e45678BM22C5a795nE6E3Bd3"),
    ],
    "fantom": [
        ("USDC", "0x04C9A0330f1b91bc4d0eAe69c1e94bT8aFBB5e0e"),
        ("WFTM", "0x21be370D5312f44cB42ce377BC9b8a0cEF1A4C83"),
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
    {
        "constant": True,
        "inputs": [],
        "name": "symbol",
        "outputs": [{"name": "", "type": "string"}],
        "type": "function",
    },
]

# CoinGecko ids for every asset we may need to price.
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

# Solana SPL token mints with known symbols.
SOL_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
}

SOL_TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"

# Display decimals for amount formatting, per asset symbol.
ASSET_DECIMALS = {
    "USDT": 2,
    "USDC": 2,
    "USDT.e": 2,
    "USDC.e": 2,
    "BTC": 8,
    "BTCB": 8,
    "WBTC": 8,
    "RBTC": 8,
    "ETH": 6,
    "MATIC": 6,
    "POL": 6,
    "AVAX": 6,
    "XDAI": 6,
    "BNB": 6,
    "RON": 6,
    "FTM": 6,
    "TRX": 3,
    "SOL": 4,
}


def display_decimals(asset: str) -> int:
    """Display precision for an asset symbol (defaults to 6)."""
    return ASSET_DECIMALS.get((asset or "").upper(), 6)
