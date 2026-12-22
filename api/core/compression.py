"""Compression gzip des réponses, sauf les fichiers déjà compressés (portraits, photos des fermes, polices)."""
from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware, GZipResponder

DEJA_COMPRESSES = ("image/png", "image/jpeg", "image/webp", "image/avif", "image/gif", "font/", "application/zip")


class _Compresseur(GZipResponder):
    async def send_with_compression(self, message):
        if message["type"] == "http.response.start":
            await super().send_with_compression(message)
            type_contenu = Headers(raw=message["headers"]).get("content-type", "")
            if type_contenu.startswith(DEJA_COMPRESSES):
                self.content_type_is_excluded = True
            return
        await super().send_with_compression(message)


class CompressionMiddleware(GZipMiddleware):
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and "gzip" in Headers(scope=scope).get("accept-encoding", ""):
            await _Compresseur(self.app, self.minimum_size, compresslevel=self.compresslevel)(scope, receive, send)
            return
        await super().__call__(scope, receive, send)
