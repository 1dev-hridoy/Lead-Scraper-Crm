const express = require("express");
const QRCode = require("qrcode");
const fs = require("fs");
const path = require("path");
const {
    default: makeWASocket,
    useMultiFileAuthState,
    DisconnectReason,
    fetchLatestBaileysVersion,
} = require("@whiskeysockets/baileys");

const PORT = process.env.WA_GATEWAY_PORT || 8091;
const HOST = process.env.WA_GATEWAY_HOST || "127.0.0.1";
const AUTH_DIR = path.join(__dirname, "auth");

let sock = null;
let qrDataUrl = null;
let connected = false;
let userJid = null;

async function start() {
    if (sock) return;
    try {
        const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
        const { version } = await fetchLatestBaileysVersion();
        sock = makeWASocket({ version, auth: state, printQRInTerminal: false });
        sock.ev.on("creds.update", saveCreds);
        sock.ev.on("connection.update", async u => {
            const { connection, lastDisconnect, qr } = u;
            if (qr) {
                qrDataUrl = await QRCode.toDataURL(qr);
            }
            if (connection === "open") {
                connected = true;
                qrDataUrl = null;
                userJid = sock.user ? sock.user.id : null;
                console.log("WhatsApp connected:", userJid);
            }
            if (connection === "close") {
                connected = false;
                userJid = null;
                const code =
                    lastDisconnect && lastDisconnect.error && lastDisconnect.error.output
                        ? lastDisconnect.error.output.statusCode
                        : null;
                const loggedOut = code === DisconnectReason.loggedOut;
                console.log(
                    "WhatsApp closed, code",
                    code,
                    loggedOut ? "(logged out — session cleared)" : "(reconnecting)",
                );
                sock = null;
                if (loggedOut) {
                    fs.rmSync(AUTH_DIR, { recursive: true, force: true });
                }
                setTimeout(start, 3000);
            }
        });
    } catch (e) {
        console.error("gateway start failed:", e && e.message ? e.message : e);
        sock = null;
        setTimeout(start, 5000);
    }
}

const app = express();
app.use(express.json());

app.get("/health", (_req, res) => res.json({ ok: true }));

app.get("/status", (_req, res) => {
    res.json({ connected, user: userJid, hasQr: !!qrDataUrl });
});

app.get("/qr", (_req, res) => {
    if (!qrDataUrl) {
        return res.status(404).json({
            error: connected ? "already connected" : "no QR yet — starting up",
        });
    }
    res.json({ qr: qrDataUrl });
});

app.post("/send", async (req, res) => {
    const { to, text } = req.body || {};
    if (!connected || !sock) {
        return res.status(503).json({ ok: false, error: "WhatsApp not connected" });
    }
    if (!to || !text) {
        return res.status(400).json({ ok: false, error: "to + text required" });
    }
    const jid = String(to).replace(/^\+/, "") + "@s.whatsapp.net";
    try {
        const m = await sock.sendMessage(jid, { text: String(text) });
        res.json({ ok: true, id: m && m.key ? m.key.id : null });
    } catch (e) {
        res.status(500).json({ ok: false, error: String((e && e.message) || e) });
    }
});

app.post("/logout", async (_req, res) => {
    try {
        if (sock) await sock.logout();
    } catch (e) {}
    sock = null;
    connected = false;
    userJid = null;
    qrDataUrl = null;
    fs.rmSync(AUTH_DIR, { recursive: true, force: true });
    start();
    res.json({ ok: true });
});

app.listen(PORT, HOST, () => {
    console.log(`wa-gateway on http://${HOST}:${PORT}`);
    start();
});
