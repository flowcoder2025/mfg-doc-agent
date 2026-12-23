"""Where an uploaded file waits while a request is read (``FILE_UPLOAD_HANDLERS``)."""

from django.core.files.uploadedfile import TemporaryUploadedFile
from django.core.files.uploadhandler import FileUploadHandler, TemporaryFileUploadHandler


class PlainNameTemporaryFiles(TemporaryFileUploadHandler):
    """Django's handler, with a temporary file whose name takes nothing from the upload.
    Django adds the uploaded name's extension, and a long one (a file name holds at most 255
    bytes) is an ``OSError``, a 500. The uploaded name itself is kept on the file object."""

    def new_file(
        self,
        field_name: str,
        file_name: str,
        content_type: str,
        content_length: int | None,
        charset: str | None = None,
        content_type_extra: dict[str, bytes] | None = None,
    ) -> None:
        FileUploadHandler.new_file(
            self, field_name, file_name, content_type, content_length, charset, content_type_extra
        )
        self.file = TemporaryUploadedFile("upload", content_type, 0, charset, content_type_extra)
        self.file.name = file_name
