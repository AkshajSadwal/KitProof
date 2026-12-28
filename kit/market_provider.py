"""Read-only HTTP adapter for the local school-supplies marketplace."""

from http.client import HTTPConnection, HTTPException
import json
from urllib.parse import quote, urlencode, urlsplit

from pydantic import Field, TypeAdapter

from .verify import StrictModel


class MarketplaceError(RuntimeError):
    pass


class AmbiguousQuery(MarketplaceError):
    pass


class Product(StrictModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=60)
    item: str = Field(min_length=1, max_length=80)
    paise: int = Field(gt=0, le=10_000_000)
    pack_quantity: int = Field(ge=1, le=100)
    stock: int = Field(ge=0, le=10000)


products_schema = TypeAdapter(list[Product])


class Marketplace:
    def __init__(self, url):
        try:
            address = urlsplit(url)
            port = address.port
        except ValueError as exc:
            raise MarketplaceError("Configure a valid loopback HTTP URL for the mock marketplace.") from exc
        if (address.scheme != "http" or address.hostname not in {"127.0.0.1", "localhost", "::1"}
                or address.username or address.password or address.path not in {"", "/"}
                or address.query or address.fragment):
            raise MarketplaceError("Configure a loopback HTTP URL for the mock marketplace.")
        self.host = "127.0.0.1" if address.hostname == "localhost" else address.hostname
        self.port = port

    def get(self, path):
        try:
            connection = HTTPConnection(self.host, self.port, timeout=3)
            try:
                connection.request("GET", path, headers={"Accept": "application/json"})
                response = connection.getresponse()
                if response.status == 404 and path.startswith("/products/"):
                    raise MarketplaceError("A selected product is no longer listed.")
                if response.status != 200:
                    raise MarketplaceError(f"Marketplace returned HTTP {response.status}.")
                body = response.read(65_537)
            finally:
                connection.close()
        except (OSError, HTTPException, ValueError) as exc:
            raise MarketplaceError("Marketplace unavailable. Check that the configured server is running.") from exc
        if len(body) > 65_536:
            raise MarketplaceError("Marketplace response exceeded its size limit.")
        try:
            return json.loads(body)
        except (ValueError, UnicodeError) as exc:
            raise MarketplaceError("Marketplace returned invalid JSON.") from exc

    def search(self, query):
        data = self.get("/search?" + urlencode({"q": query}))
        try:
            if data["currency"] != "INR" or data["query"] != query:
                raise ValueError
            products = products_schema.validate_python(data["products"])
            ids = {product.id for product in products}
            if len(ids) != len(products) or len(products) > 50 or data["count"] != len(products):
                raise ValueError
            options = data.get("suggestions", [])
            if options != []:
                if (products or not isinstance(options, list) or not 2 <= len(options) <= 50
                        or not all(isinstance(item, str) and 0 < len(item) <= 80 for item in options)):
                    raise ValueError
                raise AmbiguousQuery(f"Please clarify '{query}'. Did you mean " + " or ".join(options) + "?")
            return {product.id: product.model_dump() for product in products}
        except (KeyError, TypeError, ValueError) as exc:
            raise MarketplaceError("Marketplace returned invalid search results.") from exc

    def product(self, product_id):
        try:
            product = Product.model_validate(self.get("/products/" + quote(product_id, safe="")))
            if product.id != product_id:
                raise ValueError
            return product.model_dump()
        except ValueError as exc:
            raise MarketplaceError("Marketplace returned invalid product details.") from exc
