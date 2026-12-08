"""
AYUSHBridge MongoDB Client Configuration & Connection Utility
Provides standard connection string handling, health checks, and connection helpers
for MongoDB (port 27017).
"""

import os
import socket
from urllib.parse import urlparse

import backend.config  # Ensure .env is loaded before reading MONGODB_* env vars

# Default official MongoDB configuration
DEFAULT_MONGO_PORT = 27017
DEFAULT_MONGO_HOST = "127.0.0.1"
DEFAULT_MONGO_DB = "ayushbridge_access_ai_db"
DEFAULT_MONGO_URL = f"mongodb://{DEFAULT_MONGO_HOST}:{DEFAULT_MONGO_PORT}/{DEFAULT_MONGO_DB}"


def get_mongodb_url() -> str:
    """Retrieve MongoDB connection URL from MONGODB_URL or MONGO_URI."""
    return (
        os.environ.get("MONGODB_URL", "").strip()
        or os.environ.get("MONGO_URI", "").strip()
        or DEFAULT_MONGO_URL
    )


def mask_mongodb_url(url: str) -> str:
    """Return connection URL with password masked for safe admin telemetry display."""
    try:
        parsed = urlparse(url)
        if parsed.password:
            safe_netloc = f"{parsed.username}:***@{parsed.hostname or ''}"
            if parsed.port:
                safe_netloc += f":{parsed.port}"
            return parsed._replace(netloc=safe_netloc).geturl()
    except Exception:
        pass
    return url


def get_mongodb_connection_info() -> dict:
    """Parse and return structured MongoDB connection parameters."""
    url = get_mongodb_url()
    env_db = os.environ.get("MONGODB_DB_NAME", DEFAULT_MONGO_DB)
    try:
        parsed = urlparse(url)
        host = parsed.hostname or DEFAULT_MONGO_HOST
        port = parsed.port or DEFAULT_MONGO_PORT
        db_name = (parsed.path.lstrip("/") if parsed.path else "") or env_db
        is_srv = parsed.scheme == "mongodb+srv"
        has_auth = bool(parsed.username)
        return {
            "url": url,
            "scheme": parsed.scheme,
            "host": host,
            "port": port,
            "database": db_name,
            "is_srv": is_srv,
            "has_auth": has_auth,
            "default_port": DEFAULT_MONGO_PORT,
        }
    except Exception as e:
        return {
            "url": url,
            "scheme": "mongodb",
            "host": DEFAULT_MONGO_HOST,
            "port": DEFAULT_MONGO_PORT,
            "database": env_db,
            "is_srv": False,
            "has_auth": False,
            "default_port": DEFAULT_MONGO_PORT,
            "parse_error": str(e),
        }


def test_mongodb_socket_reachability(timeout: float = 2.0) -> dict:
    """
    Test MongoDB server connectivity.
    Uses PyMongo ping for SRV/Atlas URIs and falls back to TCP socket reachability for local hosts.
    """
    info = get_mongodb_connection_info()
    host = info["host"]
    port = info["port"]
    safe_url = mask_mongodb_url(info["url"])

    if info.get("is_srv"):
        try:
            import pymongo
            client = pymongo.MongoClient(info["url"], serverSelectionTimeoutMS=int(timeout * 1000))
            client.admin.command("ping")
            client.close()
            return {
                "connected": True,
                "host": host,
                "port": port,
                "url": safe_url,
                "message": f"Connected to MongoDB Atlas cluster ({host})",
            }
        except Exception as err:
            return {
                "connected": False,
                "host": host,
                "port": port,
                "url": safe_url,
                "error": str(err),
                "message": f"MongoDB Atlas ping failed: {err}",
            }

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((host, port))
        sock.close()
        is_connected = (result == 0)
        return {
            "connected": is_connected,
            "host": host,
            "port": port,
            "url": safe_url,
            "message": "MongoDB server is reachable on port " + str(port) if is_connected else f"No listening MongoDB service detected on {host}:{port}"
        }
    except Exception as err:
        return {
            "connected": False,
            "host": host,
            "port": port,
            "url": safe_url,
            "error": str(err),
            "message": f"Connection test failed: {err}"
        }


def get_mongo_client():
    """
    Returns a PyMongo MongoClient instance if pymongo is installed,
    otherwise raises an informative ImportError explaining how to install it.
    """
    try:
        import pymongo
    except ImportError:
        raise ImportError(
            "The 'pymongo' library is required to connect to MongoDB. "
            "Install it using: pip install pymongo"
        )
    url = get_mongodb_url()
    return pymongo.MongoClient(url)


if __name__ == "__main__":
    print("=" * 60)
    print("  AYUSHBridge MongoDB Connection Inspector")
    print("=" * 60)

    info = get_mongodb_connection_info()
    print("\n[+] Target MongoDB Configuration:")
    print(f"    - Host:         {info['host']}")
    print(f"    - Port:         {info['port']} (Standard MongoDB port)")
    print(f"    - Database:     {info['database']}")
    print(f"    - URL:          {info['url']}")
    print(f"    - Auth Enabled: {info['has_auth']}")

    print("\n[+] Testing Socket Reachability on Port " + str(info['port']) + "...")
    status = test_mongodb_socket_reachability(timeout=1.5)
    if status["connected"]:
        print(f"    SUCCESS: Connected to MongoDB at {status['host']}:{status['port']}")
    else:
        print(f"    STATUS:  {status['message']}")
        print(f"    NOTE:    To start MongoDB locally on Windows, run:")
        print(f"             mongod --dbpath <your-data-directory> --port 27017")
    print("=" * 60)

