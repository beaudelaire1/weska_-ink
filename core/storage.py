"""Static files storage used in production."""
import os

from whitenoise.storage import CompressedManifestStaticFilesStorage


class StaticFilesStorage(CompressedManifestStaticFilesStorage):
    """WhiteNoise's hashed storage, tolerant of ``{% static %}`` pointing at a folder.

    The manifest only lists files, so a template asking for a folder raises
    « Missing staticfiles manifest entry » and turns the page into an error 500.
    django-jazzmin 3.x does exactly that on every admin page
    (``data-theme-base="{% static 'vendor/bootswatch' %}"``, to which its theme chooser
    appends ``/<theme>/bootstrap.min.css``). A folder has no content hash, so its plain URL
    is returned; the unhashed copies of its files are collected and served as well.
    A missing *file* still raises, as before.
    """

    def stored_name(self, name):
        folder = name.split("?", 1)[0].split("#", 1)[0].rstrip("/")
        if folder and os.path.isdir(self.path(folder)):
            return name
        return super().stored_name(name)
