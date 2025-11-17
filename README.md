# IB Trading Bot

A professional-grade, highly scalable AI trading bot for Interactive Brokers. Built with Python using modern async architecture, event-driven design, and comprehensive risk management.

## Features

### Core Architecture
- **Event-Driven Design**: Decoupled components communicating via publish-subscribe pattern
- **Async/Await**: Non-blocking I/O for high-performance real-time trading
- **Modular Structure**: Clean separation of concerns for easy maintenance and extension
- **Type Safety**: Full type hints with Pydantic validation

### Trading Capabilities
- **Real-time Market Data**: Live quotes, bars, and depth of book
- **Historical Data**: Fetch and cache historical OHLCV data
- **Multiple Order Types**: Market, Limit, Stop, Stop-Limit, Bracket orders
- **Position Management**: Track positions, P&L, and portfolio metrics

### Strategy Framework
- **Abstract Base Class**: Easy-to-extend strategy framework
- **Multiple Timeframes**: From tick data to monthly bars
- **Signal Generation**: Structured signal objects with metadata
- **Example Strategies**: MA Crossover, Mean Reversion, Momentum

### Risk Management
- **Pre-trade Validation**: Check all orders against risk limits
- **Position Limits**: Maximum positions and position sizes
- **Loss Limits**: Daily loss and drawdown controls
- **Trading Halt**: Automatic halt on risk violations

### Operations
- **Paper Trading Mode**: Safe testing without real money
- **Live Trading Mode**: Production-ready execution
- **Logging**: Structured logging with rotation
- **Notifications**: Telegram, Slack, and email alerts

## Project Structure

```
polymarket_trading/
├── config/
│   ├── __init__.py
│   └── settings.py          # Pydantic settings configuration
├── src/
│   ├── core/
│   │   ├── connection.py     # IB connection management
│   │   ├── events.py         # Event bus system
│   │   └── exceptions.py     # Custom exceptions
│   ├── data/
│   │   ├── models.py         # Data models (Quote, Bar, Order, etc.)
│   │   ├── market_data.py    # Real-time market data
│   │   └── historical.py     # Historical data management
│   ├── strategies/
│   │   ├── base.py           # Base strategy class
│   │   ├── runner.py         # Strategy execution engine
│   │   └── examples/         # Example strategies
│   ├── execution/
│   │   ├── order_manager.py  # Order lifecycle management
│   │   └── executor.py       # IB order execution
│   ├── risk/
│   │   └── manager.py        # Risk management system
│   ├── portfolio/
│   │   └── manager.py        # Portfolio tracking
│   ├── utils/
│   │   ├── logging.py        # Logging configuration
│   │   └── notifications.py  # Alert system
│   └── main.py               # Application entry point
├── tests/                    # Test suite
├── logs/                     # Log files
├── data/                     # Data storage
├── requirements.txt
├── pyproject.toml
└── README.md
```

## Prerequisites

### Software Requirements
- Python 3.10 or higher
- Interactive Brokers account (paper or live)
- IB Gateway or Trader Workstation (TWS)

### IB Gateway/TWS Setup
1. Download IB Gateway from [Interactive Brokers](https://www.interactivebrokers.com/en/trading/ibgateway-stable.php)
2. Install and configure IB Gateway
3. Enable API connections:
   - Go to Configuration > Settings > API
   - Enable "Enable ActiveX and Socket Clients"
   - Set Socket Port (default: 7497 for paper, 7496 for live)
   - Add 127.0.0.1 to Trusted IPs

## Installation

### 1. Clone the Repository
```bash
git clone <repository-url>
cd polymarket_trading
```

### 2. Create Virtual Environment
```bash
# Windows
python -m venv venv
venv\Scripts\activate

# Linux/Mac
python -m venv venv
source venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

### 4. Configure Environment
```bash
# Copy example environment file
copy .env.example .env  # Windows
cp .env.example .env    # Linux/Mac

# Edit .env with your settings
```

## Configuration

### Environment Variables (.env)

```ini
# Interactive Brokers
IB_HOST=127.0.0.1
IB_PORT=7497              # 7497=paper, 7496=live
IB_CLIENT_ID=1
IB_ACCOUNT=               # Your IB account number

# Trading Mode
TRADING_MODE=paper        # paper or live

# Risk Management
MAX_POSITION_SIZE=10000   # Maximum USD per position
MAX_DAILY_LOSS=500        # Daily loss limit
MAX_DRAWDOWN_PERCENT=5.0  # Maximum drawdown percentage
MAX_POSITIONS=10          # Maximum concurrent positions

# Notifications (optional)
TELEGRAM_BOT_TOKEN=       # Telegram bot token
TELEGRAM_CHAT_ID=         # Telegram chat ID
SLACK_WEBHOOK_URL=        # Slack webhook URL

# Logging
LOG_LEVEL=INFO
```

## Usage

### Starting the Bot

```bash
# Activate virtual environment first
python -m src.main
```

### Paper Trading Mode
Paper trading is the default mode. Ensure IB Gateway is running with paper trading enabled on port 7497.

### Live Trading Mode
**WARNING**: Live trading involves real money. Ensure thorough testing in paper mode first.

1. Change `TRADING_MODE=live` in `.env`
2. Ensure IB Gateway is connected to your live account on port 7496
3. Start the bot

## Creating Custom Strategies

### Basic Strategy Template

```python
from src.strategies.base import BaseStrategy, Signal, SignalType
from src.data.models import OrderSide, TimeFrame

class MyStrategy(BaseStrategy):
    def __init__(self, symbols: list[str], **kwargs):
        super().__init__(
            name="My Strategy",
            symbols=symbols,
            timeframe=TimeFrame.MINUTE_5,
            **kwargs,
        )
    
    def generate_signals(self, symbol: str) -> list[Signal]:
        signals = []
        data = self.get_data(symbol)
        
        if data is None:
            return signals
        
        # Your strategy logic here
        # Example: Generate buy signal
        if your_condition:
            signal = Signal(
                signal_type=SignalType.LONG_ENTRY,
                symbol=symbol,
                side=OrderSide.BUY,
                price=data["close"].iloc[-1],
                confidence=0.8,
                reason="Your reasoning here",
            )
            signals.append(signal)
        
        return signals
```

### Registering Your Strategy

In `src/main.py`:

```python
from src.strategies.my_strategy import MyStrategy

# In _setup_strategies method:
my_strategy = MyStrategy(symbols=["AAPL", "MSFT"])
self._strategy_runner.register_strategy(my_strategy)
```

## Risk Management

The bot includes comprehensive risk controls:

| Control | Description | Default |
|---------|-------------|---------|
| Max Position Size | Maximum USD value per position | $10,000 |
| Max Daily Loss | Trading halts if exceeded | $500 |
| Max Drawdown | Maximum portfolio drawdown | 5% |
| Max Positions | Maximum concurrent positions | 10 |
| Max Order Size | Maximum shares per order | 1,000 |

### Pre-trade Checks
Every order is validated against:
- Trading halt status
- Position limits
- Order size limits
- Daily loss limits
- Drawdown limits

## Notifications

### Telegram Setup
1. Create a bot with [@BotFather](https://t.me/botfather)
2. Get your chat ID using [@userinfobot](https://t.me/userinfobot)
3. Add credentials to `.env`

### Slack Setup
1. Create an incoming webhook in Slack
2. Add webhook URL to `.env`

## Logging

Logs are stored in the `logs/` directory:
- `trading.log` - Main application logs
- `errors.log` - Error logs only
- `trades.log` - Trade execution logs

## Testing

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=src --cov-report=html

# Run specific test file
pytest tests/test_strategies.py -v
```

## Troubleshooting

### Connection Issues
1. Verify IB Gateway/TWS is running
2. Check API is enabled in IB Gateway settings
3. Verify port numbers match configuration
4. Ensure 127.0.0.1 is in trusted IPs

### No Market Data
1. Ensure you have market data subscriptions
2. Check market hours (US markets: 9:30 AM - 4:00 PM ET)
3. Verify symbol is valid

### Order Rejections
1. Check risk manager logs
2. Verify sufficient buying power
3. Ensure market is open

## Architecture Decisions

### Why Event-Driven?
- **Loose Coupling**: Components don't need direct references
- **Scalability**: Easy to add new event handlers
- **Testability**: Events can be mocked/replayed
- **Auditability**: Full event history for analysis

### Why Async/Await?
- **Non-blocking I/O**: Handle multiple data streams
- **Performance**: Efficient resource utilization
- **Responsiveness**: Don't miss market events

### Why Pydantic Settings?
- **Type Safety**: Catch configuration errors early
- **Validation**: Automatic validation of settings
- **Environment Support**: Easy .env file loading

## Contributing

1. Fork the repository
2. Create a feature branch
3. Write tests for new functionality
4. Ensure all tests pass
5. Submit a pull request

## License

MIT License - See LICENSE file for details.

## Disclaimer

**This software is for educational purposes only. Trading involves substantial risk of loss. Past performance is not indicative of future results. Always test thoroughly in paper trading mode before using real money. The authors are not responsible for any financial losses incurred from using this software.**

## Support

For issues and feature requests, please open a GitHub issue.
