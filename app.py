"""Host entry. Vercel loads the `handler` class. `python app.py` starts the desk."""

from workshop.server import DeskHandler, main


class handler(DeskHandler):
    """One request on the published host. The local server uses the same class."""


if __name__ == "__main__":
    main()
