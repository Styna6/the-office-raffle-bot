# The Office Custom Raffle Bot

A mobile-friendly Discord bot for numbered raffles where members choose their own numbers and administrators approve each entry.

## Features

- Prize name
- Total number of raffle spots
- Raffle cost per spot
- Maximum picks per member
- Optional required Discord role
- Custom rules and payment instructions
- Members choose their own numbers
- Duplicate claims are prevented
- Pending and verified number states
- Administrator approval and rejection
- Administrator manual assignment
- Move or remove claimed numbers
- Lock and unlock the raffle
- Secure random winner selection from verified entries only
- Winner redraw
- CSV export
- Persistent SQLite storage
- Phone-friendly slash commands and buttons

## Member buttons

- **Choose Number**
- **View Available Numbers**
- **Rules**

## Administrator commands

- `/raffle create`
- `/raffle pending`
- `/raffle approve`
- `/raffle reject`
- `/raffle assign`
- `/raffle move`
- `/raffle remove`
- `/raffle set-cost`
- `/raffle set-limit`
- `/raffle lock`
- `/raffle unlock`
- `/raffle draw`
- `/raffle redraw`
- `/raffle entries`
- `/raffle export`

Administrator commands require **Manage Server** or **Administrator** permission.

## Example raffle

```text
/raffle create
prize: Glow Kit
spots: 50
cost_per_spot: 10
max_picks: 3
rules: Payment must be confirmed before approval.
```

## Discord setup

1. Open the Discord Developer Portal.
2. Create a new application.
3. Open **Bot** and create the bot user.
4. Enable **Server Members Intent**.
5. Under **Installation**, enable:
   - `bot`
   - `applications.commands`
6. Recommended permissions:
   - View Channels
   - Send Messages
   - Embed Links
   - Read Message History
   - Attach Files
7. Invite the bot to your server.

## Configuration

Copy `.env.example` to a new file named `.env`.

```env
DISCORD_TOKEN=your_secret_bot_token
TEST_GUILD_ID=your_discord_server_id
DATABASE_PATH=raffles.db
BRAND_NAME=The Office
CURRENCY_SYMBOL=$
```

Never share your bot token.

## Run locally

```bash
python -m pip install -r requirements.txt
python bot.py
```

## iPhone users

An iPhone cannot keep the Python bot running continuously. Upload this project to a hosting provider such as Railway, Render, or another Python-compatible host. Add the values from `.env.example` as environment variables in the hosting dashboard.

## Important

Before running paid raffles, review any laws and platform or payment-provider rules that apply to your location and community.
