# OpenAPI Specification

Each AstroDash deployment serves its own OpenAPI 3.1 document, without
sign-in:

- Production: <https://astrodash.scimma.org/astrodash/api/v1/openapi.json>
- Development: <https://astrodash-dev.scimma.org/astrodash/api/v1/openapi.json>
- Local: <http://localhost:4000/astrodash/api/v1/openapi.json>

The served document names the deployment that served it as its only server,
reports the running version, and states that deployment's request limits. Its
source is `app/astrodash/api/openapi.json` in the repository, and the test
suite fails when it and the routes disagree.

You can import the document into tools like Postman, Insomnia, or any
OpenAPI-compatible client for testing and exploration.

For endpoint details, see the [API endpoint documentation](endpoints/).
