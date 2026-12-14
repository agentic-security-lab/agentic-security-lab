import os
import struct
import pyodbc
from azure.identity import DefaultAzureCredential


SQL_SERVER = os.environ["SQL_SERVER"]
SQL_DATABASE = os.environ["SQL_DATABASE"]
MCP_CLIENT_ID = os.environ["AZURE_CLIENT_ID"]


credential = DefaultAzureCredential(
    managed_identity_client_id=MCP_CLIENT_ID
)


def get_connection():
    token = credential.get_token(
        "https://database.windows.net/.default"
    )

    connection_string = (
        "Driver={ODBC Driver 18 for SQL Server};"
        f"Server=tcp:{SQL_SERVER},1433;"
        f"Database={SQL_DATABASE};"
        "Encrypt=yes;"
        "TrustServerCertificate=no;"
    )

    # SQL Server ODBC access-token attribute.
    SQL_COPT_SS_ACCESS_TOKEN = 1256

    # The SQL Server ODBC driver expects:
    #
    #   4-byte token length
    #   followed by the UTF-16LE token bytes
    #
    token_bytes = token.token.encode("utf-16-le")

    token_struct = struct.pack(
        f"<I{len(token_bytes)}s",
        len(token_bytes),
        token_bytes,
    )

    print("Connecting to Azure SQL...", flush=True)

    connection = pyodbc.connect(
        connection_string,
        attrs_before={
            SQL_COPT_SS_ACCESS_TOKEN: token_struct
        },
        timeout=10,
    )

    print("Connected to Azure SQL.", flush=True)

    return connection