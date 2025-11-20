# LMS Telegram Bot

A Python-based Telegram bot for interacting with the **University of Isfahan LMS**.  
Fast, lightweight, no browser automation — everything is done through HTTP + XPath.

## Features
- Login to LMS (username/password stored locally)
- Auto-login on bot restart
- Fetch assignments (upcoming & past)
- Fetch unread notifications
- Check class messages every hour
- Send automatic alerts for new posts/homework
- Persian date parsing (Jalali)
- Per-user persistent database (JSON)
- Inline buttons for navigation

## Requirements
Install dependencies:

```
pip install python-telegram-bot[job-queue] requests lxml jdatetime
```

## How to Run
```
python lms.py
```

## Notes
- Requires Python 3.10+
- Stores user credentials in `users_db.json`
- No headless browser — pure HTTP session
- Designed for Windows servers

## License
MIT License
