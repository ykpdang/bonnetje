# Notifications

Bonnetje can send you a message when something needs your attention, and a summary of your spending. It uses [Apprise](https://github.com/caronc/apprise), which can post to ntfy, Telegram, email, Discord, Slack, Pushover and many more.

## Set it up

1. Pick a service and find its Apprise URL in the [Apprise service list](https://appriseit.com/services/). For example:
   - `ntfy://my-secret-topic` for [ntfy](https://ntfy.sh)
   - `tgram://BOT_TOKEN/CHAT_ID` for Telegram
   - `mailto://user:app-password@gmail.com` for email
2. Add the URL in the app. You can add up to 10 by default; an admin can change that. Bonnetje checks that Apprise understands the URL.
3. Press the test button. The background worker sends the message, so it can take up to half a minute to arrive.

The URL usually holds a token, so Bonnetje stores it encrypted with `BONNETJE_TOKEN_ENCRYPTION_KEY`. After you save it, the app only shows the kind of service, never the URL. The logs never contain it.

## What you get

You can switch each of these off.

| Message | When |
| --- | --- |
| AH account needs relinking | Once, when your Albert Heijn login stops working. You only get another one if it happens again after you link your account. |
| Sync keeps failing | Once, when the daily sync failed on three days in a row. |
| Weekly summary | On the weekday and hour you choose (Europe/Amsterdam). It covers the last full week, Monday to Sunday: what you spent compared with a usual week, how your monthly budget is going if you set one, and the most notable findings. It ends with a link to the app. |
| Monthly summary | Off by default. On the 1st of the month at the same hour, for the month before. |

- Summaries only cover your own receipts, not your household's.
- You never get two summaries for the same week or month, even if you change the weekday or hour.
- When a message can't be delivered, Bonnetje tries again an hour later.

## For the person running Bonnetje

- Set `BONNETJE_PUBLIC_URL` to the address people open. The summaries link to it.
- To stop all notifications for everyone, turn off "Notifications" on the Admin page, or set `BONNETJE_NOTIFICATIONS_ENABLED=false`. The app then tells people that notifications are off.
- To change how many URLs each user may add, change "Notification URLs per person" on the Admin page, or set `BONNETJE_NOTIFICATIONS_MAX_TARGETS`. The default is 10, and 0 means no limit. Admins have no limit.
- Run one worker. If two run by mistake, only one sends at a time, so nobody gets a message twice.

### Messages to your own network

The server sends the messages, so a URL could make it connect to a service on your own network. To prevent that, Bonnetje checks every URL for normal users:

- Only common push, chat and mail services are accepted, plus `json://` and `form://`. Local schemes such as `file://` are refused.
- Every connection a message makes must go to a public address. Refused are loopback, private (192.168.x.x, 10.x.x.x, 172.16 to 31.x.x, fc00::/7), link-local, site-local (fec0::/10), carrier-grade NAT (100.64.x.x), cloud metadata, multicast and reserved addresses, also when wrapped in an IPv6 address. The check looks at the address actually connected to, so a host name that changes its address can't get around it.
- One URL per entry. Apprise can read several URLs from one text separated by spaces or commas, so Bonnetje refuses an entry that loads as more than one service (`one_url_per_target`). The service Apprise loaded, not the text typed, must be on the list above.
- Redirects are not followed, even when the URL asks for it with `redirect=yes`. The one exception is the mail key lookup of `mailto://...?wkd=yes`, and each of its connections is still checked.
- A URL is checked when it is saved, so most mistakes get a clear error right away, and again before every message.

Admins skip the address checks.

**Self-hosted ntfy or another service on your network?** Turn on "Allow private addresses" on the Admin page, or set `BONNETJE_NOTIFICATIONS_ALLOW_PRIVATE=true`. If the variable is set, it wins and the switch on the Admin page is locked. This lifts the address checks for everyone on the instance, so only do it when you trust all its users.

**Proxy.** Apprise can't be told to ignore the proxy environment variables, and through a proxy the address check would only see the proxy. So while `HTTPS_PROXY`, `HTTP_PROXY` or `ALL_PROXY` is set for the worker or the api, messages to normal users are not sent (the log says `proxy_configured`). This doesn't affect admins, or anyone while "Allow private addresses" is on. The check only covers connections made through Python's sockets.
