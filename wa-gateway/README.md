# wa-gateway — Baileys WhatsApp gateway for the Lead CRM

Links the owner's WhatsApp by QR code (like WhatsApp Web) and sends
plain-text messages to lead numbers. The CRM talks to it on localhost
only (`http://127.0.0.1:8091`).

## Run

```bash
npm install
node server.js          # or under pm2: pm2 start server.js --name wa-gateway
```

## Link your WhatsApp

1. Start the gateway, open the CRM's WhatsApp page, pick provider **Baileys**.
2. A QR code appears — scan it from WhatsApp on your phone
   (Settings → Linked devices → Link a device).
3. The page then shows the linked number. Sending from the CRM now goes
   out from your own WhatsApp.

To unlink: the **Disconnect** button on the WhatsApp page (or delete the
`auth/` folder while the gateway is stopped — a fresh QR appears on the
next start).

## Honest limits

- This is the unofficial WhatsApp Web protocol (Baileys), not the official
  Cloud API. Bulk cold messages from a normal number can get that number
  banned — the CRM's delay + daily cap apply here too, keep volumes human.
- No voice/video calls — messaging only.
- `auth/` holds the WhatsApp session. Never copy or share it.
