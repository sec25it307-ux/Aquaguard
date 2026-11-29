"""
Production WSGI entry point for AQUAGUARD.
Ensures the SQLite database is initialized before serving requests.

Windows (Waitress):
    waitress-serve --host=0.0.0.0 --port=5000 wsgi:application

Linux (Gunicorn):
    gunicorn --bind 0.0.0.0:5000 --workers 2 wsgi:application
"""

from app import app as application, initialize_database

initialize_database()

if __name__ == "__main__":
    application.run()
