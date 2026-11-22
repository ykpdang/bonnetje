# Linking your Albert Heijn account

You do this once. It takes about five minutes.

**Use Chrome on a computer.** Firefox often doesn't show the response you need to copy, so these steps are written for Chrome.

**Your Albert Heijn password never reaches this app.** You log in on the real Albert Heijn website and copy one code from it into the app. The app uses the code once, keeps the login it gets back (encrypted), and throws the pasted text away.

Why by hand? Albert Heijn protects its login with a captcha and a code sent by text message or email. A program can't get past that, so you log in yourself and give the app the result.

## Steps

1. In the app, go to **Settings**.
2. Under **Your phone**, pick **iPhone** or **Android**: the phone you use the Albert Heijn app on. The app then talks to Albert Heijn the way that app does. Click **Open AH login**. The Albert Heijn login page opens in a new tab.
3. In that new tab, open the developer tools **before** you log in. They only record the tab they were opened in.
   - Press `F12`, or right-click the page and choose **Inspect**.
   - Click the **Network** tab.
   - Keep it open until the end.
4. Log in at Albert Heijn, with the captcha and the code Albert Heijn sends you.
5. After the code step, the browser tries to open a link that starts with `appie://`. It can't, so the page may look blank or stuck. That is normal.
6. In the filter box at the top of the Network tab, type `ingelogd`. Click the request whose name starts with `ingelogd`. If there are several, pick the last one.
7. In the panel on the right, click **Response** (next to **Headers** and **Preview**). Chrome may show the request as failed or cancelled. That is normal.
8. Click in the response text, select all and copy it (`Ctrl+A`, `Ctrl+C`; on a Mac `Cmd+A`, `Cmd+C`). It contains `appie://login-exit?code=` followed by a long code. If Response is empty, right-click the request and choose **Copy**, then **Copy response**.
9. Go back to the app, paste it into the box and click **Link account**. Do this within a few minutes: the code expires quickly.

You can paste the whole response, just the code, or just the `appie://login-exit?code=...` address.

The first sync starts right away and takes several minutes, because it fetches all your receipts. After that, the app syncs once a day.

## If it doesn't work

| Problem | What to do |
| --- | --- |
| "No code found" | You copied the wrong request, or the response was empty. Check that the request name starts with `ingelogd` and copy its Response again. |
| "AH didn't accept this code" | The code expired, or a different phone type is picked now than when you clicked **Open AH login**. Check the phone type, log in again from step 2, and paste the new code quickly. |
| No `ingelogd` request in the list | The developer tools were opened too late. Close the Albert Heijn tab and start again from step 2. If the page logs you in straight away, press `F5` in the Albert Heijn tab with the Network tab open. |

## When your login expires

The app renews the Albert Heijn login before it expires, and tries once more when Albert Heijn rejects it. If the app was off for a long time, or Albert Heijn ended the login, renewing fails. The dashboard then shows a banner, and Settings shows "Needs relinking" with Albert Heijn's answer.

If Albert Heijn can't be reached while renewing, the account stays linked and the next sync tries again.

To fix it, repeat the steps above. Your receipts are kept, and the next sync fetches what you missed, as far back as Albert Heijn still has it.

## Switching between iPhone and Android

Settings shows which phone type your account is linked as. To switch, pick the other one under **Your phone** and repeat the steps. The new link replaces the old one. Your receipts are kept.

## Unlinking

Click **Unlink** in Settings. Syncing stops and the stored Albert Heijn login is deleted. Your receipts stay in the app.
