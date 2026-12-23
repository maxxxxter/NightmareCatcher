"""Datenbank: Verbindung (conn), versionierte Migrationen (schema), ein Repo je Tabelle.

Repos sind synchron. In async-Code (Loops) bitte über
`await asyncio.to_thread(repo_x.funktion, ...)` aufrufen; Endpunkte, die nur
DB-Arbeit machen, werden als normale `def` deklariert (FastAPI führt sie im
Threadpool aus).
"""
from nc.db.conn import init, close, connection  # noqa: F401
