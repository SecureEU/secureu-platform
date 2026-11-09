from opensearchpy import OpenSearch

from app.config import settings

client = OpenSearch(
    hosts=[{"host": settings.opensearch_host, "port": settings.opensearch_port}],
    http_auth=(settings.opensearch_user, settings.opensearch_password),
    use_ssl=settings.opensearch_use_ssl,
    verify_certs=settings.opensearch_verify_certs,
    ssl_show_warn=False,
    # Without a timeout a slow or wedged cluster holds the request thread open
    # until the client gives up, which is never.
    timeout=settings.opensearch_timeout,
    max_retries=1,
    retry_on_timeout=True,
)


def get_client() -> OpenSearch:
    return client
