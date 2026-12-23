"""Benachrichtigungen (Paket P5).

- channels.py    Versand je Kanal: ntfy, Telegram, Gotify, Webhook, Mail, MQTT
- policy.py      Mindest-Schwere, Ruhezeiten, Kategorie-Schalter
- dispatcher.py  Listener auf neue Ereignisse, Bündelung, Störungsfälle, Loop "notify_dispatch"
- mail_report.py periodischer Mail-Bericht (aus v1.4, Loop "mail_report")
- mqtt.py        schlanker MQTT-Client, Home-Assistant-Discovery, Loop "notify_mqtt"
- mailer.py      SMTP-Versand und Berichtstext (aus v1.4)
"""
