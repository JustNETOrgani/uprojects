import json
from typing import Any, Dict, Optional
import aiohttp
from app.core.config import settings
import logging

logger = logging.getLogger(__name__)


class IPFSService:
    """
    IPFS service for decentralized storage of product data
    Uses the current IPFS HTTP API (api/v0)
    """
    
    def __init__(self):
        self.ipfs_gateway = getattr(
            settings, "IPFS_GATEWAY", "http://127.0.0.1:5001"
        ).rstrip("/")
        self.public_gateway = getattr(
            settings, "IPFS_PUBLIC_GATEWAY", "https://ipfs.io/ipfs/"
        ).rstrip("/")
    
    async def _make_request(
        self,
        endpoint: str,
        method: str = 'POST',
        params: Optional[Dict[str, str]] = None,
        files: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Make HTTP request to IPFS API"""
        try:
            url = f"{self.ipfs_gateway}/api/v0/{endpoint}"
            
            timeout = aiohttp.ClientTimeout(total=120)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                if method == 'POST':
                    if files:
                        form_data = aiohttp.FormData()
                        for key, value in files.items():
                            form_data.add_field(key, value[0], filename=value[1])
                        async with session.post(
                            url, params=params, data=form_data
                        ) as response:
                            result = await response.text()
                    else:
                        async with session.post(url, params=params) as response:
                            result = await response.text()
                else:
                    async with session.get(url, params=params) as response:
                        result = await response.text()
                
                if response.status == 200:
                    return {"success": True, "data": result.strip()}
                else:
                    return {"success": False, "error": f"HTTP {response.status}: {result}"}
                    
        except Exception as e:
            logger.error(f"IPFS request error: {e}")
            return {"success": False, "error": str(e)}
    
    async def add_data(
        self, data: Dict[str, Any], filename: str = "product_data.json"
    ) -> Dict[str, Any]:
        """
        Add product data to IPFS
        Returns: Dict with 'success', 'hash', 'size'
        """
        try:
            # Convert data to JSON string
            json_data = json.dumps(data, indent=2, default=str)
            
            # Create file-like object
            import io
            file_obj = io.BytesIO(json_data.encode('utf-8'))
            
            # Prepare files for upload
            files = {
                'file': (file_obj, filename)
            }
            
            result = await self._make_request("add", method='POST', files=files)
            
            if result["success"]:
                # Parse the JSON response from IPFS
                try:
                    response_data = json.loads(result["data"])
                    ipfs_hash = response_data.get("Hash")
                    size = response_data.get("Size", len(json_data))
                    name = response_data.get("Name", filename)
                    
                    if ipfs_hash:
                        pin_result = await self.pin_data(ipfs_hash)
                        if not pin_result["success"]:
                            return {
                                "success": False,
                                "error": (
                                    f"IPFS added {ipfs_hash} but pinning failed: "
                                    f"{pin_result.get('error', 'unknown error')}"
                                ),
                            }
                        
                        return {
                            "success": True,
                            "hash": ipfs_hash,
                            "size": size,
                            "name": name,
                            "public_url": self.get_public_url(ipfs_hash)
                        }
                    else:
                        return {"success": False, "error": "No hash in IPFS response"}
                except json.JSONDecodeError:
                    return {"success": False, "error": "Invalid JSON response from IPFS"}
            else:
                return result
                
        except Exception as e:
            logger.error(f"Error adding data to IPFS: {e}")
            return {"success": False, "error": str(e)}
    
    async def get_data(self, ipfs_hash: str) -> Dict[str, Any]:
        """
        Retrieve product data from IPFS
        Returns: Dict with 'success' and 'data' or 'error'
        """
        try:
            result = await self._make_request(
                "cat", method='POST', params={"arg": ipfs_hash}
            )
            
            if result["success"]:
                try:
                    data = json.loads(result["data"])
                    return {"success": True, "data": data}
                except json.JSONDecodeError:
                    return {"success": True, "data": result["data"]}  # Return raw data if not JSON
            else:
                return result
                
        except Exception as e:
            logger.error(f"Error getting data from IPFS: {e}")
            return {"success": False, "error": str(e)}
    
    async def pin_data(self, ipfs_hash: str) -> Dict[str, Any]:
        """
        Pin data to IPFS to ensure it's not garbage collected
        """
        try:
            result = await self._make_request(
                "pin/add", method='POST', params={"arg": ipfs_hash}
            )
            if result["success"]:
                return {"success": True, "message": "Data pinned successfully"}
            else:
                return result
        except Exception as e:
            logger.error(f"Error pinning data to IPFS: {e}")
            return {"success": False, "error": str(e)}
    
    async def unpin_data(self, ipfs_hash: str) -> Dict[str, Any]:
        """
        Unpin data from IPFS
        """
        try:
            result = await self._make_request(
                "pin/rm", method='POST', params={"arg": ipfs_hash}
            )
            return result
        except Exception as e:
            logger.error(f"Error unpinning data from IPFS: {e}")
            return {"success": False, "error": str(e)}
    
    def get_public_url(self, ipfs_hash: str) -> str:
        """
        Get public URL for accessing IPFS data
        """
        return f"{self.public_gateway.rstrip('/')}/{ipfs_hash}"
    
    async def _get_or_create_ipns_key(self, key_name: str) -> Dict[str, Any]:
        key_list = await self._make_request("key/list")
        if not key_list["success"]:
            return key_list

        try:
            keys = json.loads(key_list["data"]).get("Keys", [])
        except (json.JSONDecodeError, AttributeError) as exc:
            return {"success": False, "error": f"Invalid IPFS key list: {exc}"}

        for key in keys:
            if key.get("Name") == key_name:
                return {"success": True, "key": key}

        key_result = await self._make_request(
            "key/gen",
            params={"arg": key_name, "type": "ed25519"},
        )
        if not key_result["success"]:
            return key_result
        try:
            return {"success": True, "key": json.loads(key_result["data"])}
        except json.JSONDecodeError as exc:
            return {"success": False, "error": f"Invalid IPFS key response: {exc}"}

    async def resolve_ipns_name(self, ipns_name: str) -> Dict[str, Any]:
        result = await self._make_request(
            "name/resolve",
            params={"arg": ipns_name, "recursive": "true"},
        )
        if not result["success"]:
            return result
        try:
            resolved_path = json.loads(result["data"]).get("Path", "")
        except (json.JSONDecodeError, AttributeError) as exc:
            return {"success": False, "error": f"Invalid IPNS resolution response: {exc}"}

        if not resolved_path.startswith("/ipfs/"):
            return {
                "success": False,
                "error": f"IPNS name resolved to an unexpected path: {resolved_path}",
            }
        return {
            "success": True,
            "ipfs_path": resolved_path,
            "ipfs_hash": resolved_path[len("/ipfs/"):],
        }

    async def store_product_data(
        self,
        product_data: Dict[str, Any],
        ipns_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Store a product snapshot and publish its stable IPNS name to the new CID.
        """
        try:
            product_id = product_data.get("id")
            if product_id is None:
                return {"success": False, "error": "Product ID is required for IPNS storage"}

            # Add metadata
            ipfs_data = {
                "type": "product",
                "version": "2.0",
                "timestamp": product_data.get("created_at"),
                "product": product_data
            }
            
            filename = f"product_{product_id}.json"
            
            result = await self.add_data(ipfs_data, filename)
            if not result["success"]:
                return result

            key_name = f"product-{product_id}"
            key_result = await self._get_or_create_ipns_key(key_name)
            if not key_result["success"]:
                return key_result

            key = key_result["key"]
            published_name = key.get("Id")
            if not published_name:
                return {"success": False, "error": "IPFS key response did not contain an IPNS name"}
            if ipns_name and ipns_name != published_name:
                return {
                    "success": False,
                    "error": (
                        f"Configured IPNS key {key_name} resolves to {published_name}, "
                        f"not the product's stored IPNS name {ipns_name}"
                    ),
                }

            publish_result = await self._make_request(
                "name/publish",
                params={
                    "arg": f"/ipfs/{result['hash']}",
                    "key": key_name,
                    "lifetime": settings.IPNS_PUBLISH_LIFETIME,
                    "ttl": settings.IPNS_PUBLISH_TTL,
                },
            )
            if not publish_result["success"]:
                return publish_result

            try:
                publish_response = json.loads(publish_result["data"])
            except json.JSONDecodeError as exc:
                return {"success": False, "error": f"Invalid IPNS publish response: {exc}"}

            actual_name = publish_response.get("Name")
            actual_path = publish_response.get("Value")
            if actual_name != published_name or actual_path != f"/ipfs/{result['hash']}":
                return {
                    "success": False,
                    "error": (
                        "IPNS publish response did not match the requested product "
                        f"snapshot: {publish_response}"
                    ),
                }

            return {
                "success": True,
                "ipfs_hash": result["hash"],
                "ipfs_url": self.get_public_url(result["hash"]),
                "public_url": self.get_public_url(result["hash"]),
                "ipns_name": published_name,
                "ipns_url": f"https://ipfs.io/ipns/{published_name}",
                "size": result["size"],
                "filename": filename,
            }
        except Exception as e:
            logger.exception("Error storing product data in IPFS/IPNS")
            return {"success": False, "error": str(e)}

    async def retrieve_product_data(self, ipfs_hash: str) -> Dict[str, Any]:
        """
        Retrieve a product snapshot by immutable IPFS CID.
        """
        try:
            result = await self.get_data(ipfs_hash)
            
            if result["success"]:
                data = result["data"]
                
                # Validate data structure
                if isinstance(data, dict) and data.get("type") == "product":
                    return {
                        "success": True,
                        "product_data": data.get("product", {}),
                        "metadata": {
                            "version": data.get("version"),
                            "timestamp": data.get("timestamp"),
                            "type": data.get("type")
                        }
                    }
                else:
                    return {"success": False, "error": "Invalid data format"}
            else:
                return result
                
        except Exception as e:
            logger.error(f"Error retrieving product data from IPFS: {e}")
            return {"success": False, "error": str(e)}

    async def retrieve_product_data_from_ipns(self, ipns_name: str) -> Dict[str, Any]:
        resolution = await self.resolve_ipns_name(ipns_name)
        if not resolution["success"]:
            return resolution
        result = await self.retrieve_product_data(resolution["ipfs_path"])
        if result["success"]:
            result["ipns_name"] = ipns_name
            result["ipfs_hash"] = resolution["ipfs_hash"]
        return result
    
    async def is_connected(self) -> bool:
        """
        Check if IPFS node is accessible
        """
        result = await self._make_request("version")
        return result["success"]
    
    async def get_node_info(self) -> Dict[str, Any]:
        """
        Get IPFS node information
        """
        result = await self._make_request("version")
        if result["success"]:
            try:
                return {"success": True, "node_info": json.loads(result["data"])}
            except json.JSONDecodeError:
                return {"success": True, "node_info": {"version": result["data"]}}
        return result
    
    def get_status(self) -> Dict[str, Any]:
        """
        Get current IPFS service status
        """
        return {
            "ipfs_gateway": self.ipfs_gateway,
            "public_gateway": self.public_gateway,
            "status": "configured",
        }
