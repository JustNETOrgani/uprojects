// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import "@openzeppelin/contracts/access/AccessControl.sol";
import "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";

contract AntiCounterfeit is AccessControl {
    bytes32 public constant MANUFACTURER_ROLE = keccak256("MANUFACTURER_ROLE");
    bytes32 public constant ADMIN_ROLE = keccak256("ADMIN_ROLE");
    bytes32 public constant CERTIFIER_ROLE = keccak256("CERTIFIER_ROLE");

    enum ManufacturerStatus {
        Unregistered,
        Active,
        Suspended,
        Revoked
    }

    enum ProductState {
        Registered,
        Transferred,
        UnderReview
    }

    struct RegistrationRecord {
        address manufacturer;
        bytes32 ipfsDigest;
        bytes32 metadataHash;
        bytes32 commit;
        bytes signature;
        uint256 batchNo;
        uint256 batchSize;
        uint256 nonce;
        uint256 deadline;
        uint256 registeredAt;
        uint256 blockNumber;
        ProductState state;
    }

    struct ManufacturerCheckpoint {
        uint256 blockNumber;
        bool active;
    }

    string public constant EIP712_NAME = "AntiCounterfeit";
    string public constant EIP712_VERSION = "1";
    bytes32 private constant EIP712_DOMAIN_TYPEHASH =
        keccak256(
            "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
        );
    bytes32 private constant PRODUCT_REGISTRATION_TYPEHASH =
        keccak256(
            "ProductRegistration(uint256 productId,bytes32 ipfsDigest,bytes32 metadataHash,bytes32 commit,address manufacturer,uint256 batchNo,uint256 batchSize,uint256 nonce,uint256 deadline)"
        );

    uint256 private _productCount;
    mapping(address => ManufacturerStatus) public manufacturerStatus;
    mapping(address => bytes32) public manufacturerCertificateHash;
    mapping(address => ManufacturerCheckpoint[]) private manufacturerCheckpoints;
    mapping(uint256 => RegistrationRecord) private registrationRecords;
    mapping(address => uint256) public nonces;
    mapping(address => mapping(uint256 => uint256)) public batchCount;
    mapping(bytes32 => uint256) public metadataCount;

    event ManufacturerRegistered(address indexed manufacturer, bytes32 certHash);
    event ManufacturerSuspended(address indexed manufacturer);
    event ManufacturerRevoked(address indexed manufacturer);
    event ProductRegistrationV2(
        uint256 indexed productId,
        address indexed manufacturer,
        bytes32 ipfsDigest,
        bytes32 metadataHash,
        bytes32 commit,
        uint256 batchNo,
        uint256 batchSize,
        uint256 registeredAt,
        uint256 blockNumber
    );
    event ProductStateChanged(uint256 indexed productId, ProductState state);
    event CertifierAdded(address indexed account);
    event CertifierRemoved(address indexed account);

    constructor() {
        _grantRole(DEFAULT_ADMIN_ROLE, msg.sender);
        _grantRole(ADMIN_ROLE, msg.sender);
        _grantRole(CERTIFIER_ROLE, msg.sender);
    }

    function grantRole(bytes32 role, address account) public override {
        require(
            role != MANUFACTURER_ROLE &&
                role != ADMIN_ROLE &&
                role != CERTIFIER_ROLE,
            "Use dedicated role function"
        );
        super.grantRole(role, account);
    }

    function revokeRole(bytes32 role, address account) public override {
        require(
            role != MANUFACTURER_ROLE &&
                role != ADMIN_ROLE &&
                role != CERTIFIER_ROLE,
            "Use dedicated role function"
        );
        super.revokeRole(role, account);
    }

    function renounceRole(
        bytes32 role,
        address callerConfirmation
    ) public override {
        require(
            role != MANUFACTURER_ROLE &&
                role != ADMIN_ROLE &&
                role != CERTIFIER_ROLE,
            "Use dedicated role function"
        );
        super.renounceRole(role, callerConfirmation);
    }

    /// @notice Lets the admin (the certifying body that deployed the contract) hand the certifier role
    ///         to another account, for example to rotate a key. The generic grantRole/revokeRole
    ///         are blocked for this role. The contract does not enforce a multi-signature or time lock.
    function addCertifier(address account) external onlyRole(DEFAULT_ADMIN_ROLE) {
        require(account != address(0), "Invalid certifier address");
        _grantRole(CERTIFIER_ROLE, account);
        emit CertifierAdded(account);
    }

    function removeCertifier(address account) external onlyRole(DEFAULT_ADMIN_ROLE) {
        require(hasRole(CERTIFIER_ROLE, account), "Not a certifier");
        _revokeRole(CERTIFIER_ROLE, account);
        emit CertifierRemoved(account);
    }

    function registerManufacturer(
        address account,
        bytes32 certHash
    ) external onlyRole(CERTIFIER_ROLE) {
        require(account != address(0), "Invalid manufacturer address");
        require(certHash != bytes32(0), "Certificate hash is required");
        ManufacturerStatus currentStatus = manufacturerStatus[account];
        require(
            currentStatus != ManufacturerStatus.Active,
            "Manufacturer already active"
        );
        require(
            currentStatus != ManufacturerStatus.Revoked,
            "Manufacturer revoked"
        );

        manufacturerCertificateHash[account] = certHash;
        manufacturerStatus[account] = ManufacturerStatus.Active;
        _grantRole(MANUFACTURER_ROLE, account);
        emit ManufacturerRegistered(account, certHash);
    }

    function suspendManufacturer(
        address account
    ) external onlyRole(CERTIFIER_ROLE) {
        require(
            manufacturerStatus[account] == ManufacturerStatus.Active,
            "Manufacturer not active"
        );
        manufacturerStatus[account] = ManufacturerStatus.Suspended;
        _revokeRole(MANUFACTURER_ROLE, account);
        emit ManufacturerSuspended(account);
    }

    function revokeManufacturer(
        address account
    ) external onlyRole(CERTIFIER_ROLE) {
        ManufacturerStatus currentStatus = manufacturerStatus[account];
        require(
            currentStatus == ManufacturerStatus.Active ||
                currentStatus == ManufacturerStatus.Suspended,
            "Manufacturer not registered"
        );
        manufacturerStatus[account] = ManufacturerStatus.Revoked;
        _revokeRole(MANUFACTURER_ROLE, account);
        emit ManufacturerRevoked(account);
    }

    function _grantRole(
        bytes32 role,
        address account
    ) internal override {
        bool alreadyGranted = hasRole(role, account);
        super._grantRole(role, account);
        if (!alreadyGranted && role == MANUFACTURER_ROLE) {
            _recordManufacturerStatus(account, true);
        }
    }

    function _revokeRole(
        bytes32 role,
        address account
    ) internal override {
        bool alreadyGranted = hasRole(role, account);
        super._revokeRole(role, account);
        if (alreadyGranted && role == MANUFACTURER_ROLE) {
            _recordManufacturerStatus(account, false);
        }
    }

    function _recordManufacturerStatus(
        address account,
        bool active
    ) private {
        uint256 len = manufacturerCheckpoints[account].length;
        // Checkpoint block numbers never exceed the current block, so ">=" means "same block".
        if (
            len > 0 &&
            manufacturerCheckpoints[account][len - 1].blockNumber >= block.number
        ) {
            manufacturerCheckpoints[account][len - 1].active = active;
        } else {
            manufacturerCheckpoints[account].push(
                ManufacturerCheckpoint({
                    blockNumber: block.number,
                    active: active
                })
            );
        }
    }

    function isActiveManufacturerAt(
        address account,
        uint256 atBlock
    ) public view returns (bool) {
        ManufacturerCheckpoint[] storage history = manufacturerCheckpoints[
            account
        ];
        uint256 low = 0;
        uint256 high = history.length;
        while (low < high) {
            uint256 mid = low + (high - low) / 2;
            if (history[mid].blockNumber <= atBlock) {
                low = mid + 1;
            } else {
                high = mid;
            }
        }
        return low > 0 && history[low - 1].active;
    }

    function nextProductId() external view returns (uint256) {
        return _productCount + 1;
    }

    function getTotalProducts() external view returns (uint256) {
        return _productCount;
    }

    function eip712Domain()
        external
        view
        returns (
            string memory name,
            string memory version,
            uint256 chainId,
            address verifyingContract
        )
    {
        return (EIP712_NAME, EIP712_VERSION, block.chainid, address(this));
    }

    function registerProduct(
        uint256 productId,
        bytes32 ipfsDigest,
        bytes32 metadataHash,
        bytes32 commit,
        address manufacturer,
        uint256 batchNo,
        uint256 batchSize,
        uint256 nonce,
        uint256 deadline,
        bytes calldata signature
    ) external {
        require(productId == _productCount + 1, "Invalid product ID");
        require(batchSize > 0, "Batch size must be positive");
        require(ipfsDigest != bytes32(0), "IPFS digest required");
        require(metadataHash != bytes32(0), "Metadata hash required");
        require(commit != bytes32(0), "Commitment required");
        // The signature deadline is an inherent wall-clock bound; a few seconds of block-timestamp
        // drift does not affect it. Accepted and documented in the security analysis.
        // slither-disable-next-line timestamp
        require(block.timestamp <= deadline, "Signature expired");
        require(
            manufacturerStatus[manufacturer] == ManufacturerStatus.Active &&
                hasRole(MANUFACTURER_ROLE, manufacturer),
            "Not active manufacturer"
        );
        require(nonce == nonces[manufacturer], "Invalid nonce");
        require(
            ECDSA.recover(
                _registrationDigest(
                    productId,
                    ipfsDigest,
                    metadataHash,
                    commit,
                    manufacturer,
                    batchNo,
                    batchSize,
                    nonce,
                    deadline
                ),
                signature
            ) == manufacturer,
            "Invalid registration signature"
        );

        _productCount += 1;
        nonces[manufacturer] = nonce + 1;
        RegistrationRecord storage record = registrationRecords[productId];
        record.manufacturer = manufacturer;
        record.ipfsDigest = ipfsDigest;
        record.metadataHash = metadataHash;
        record.commit = commit;
        record.signature = signature;
        record.batchNo = batchNo;
        record.batchSize = batchSize;
        record.nonce = nonce;
        record.deadline = deadline;
        record.registeredAt = block.timestamp;
        record.blockNumber = block.number;
        record.state = ProductState.Registered;
        batchCount[manufacturer][batchNo] += 1;
        metadataCount[metadataHash] += 1;

        emit ProductRegistrationV2(
            productId,
            manufacturer,
            ipfsDigest,
            metadataHash,
            commit,
            batchNo,
            batchSize,
            block.timestamp,
            block.number
        );
    }

    function _registrationDigest(
        uint256 productId,
        bytes32 ipfsDigest,
        bytes32 metadataHash,
        bytes32 commit,
        address manufacturer,
        uint256 batchNo,
        uint256 batchSize,
        uint256 nonce,
        uint256 deadline
    ) private view returns (bytes32) {
        bytes32 structHash = keccak256(
            abi.encode(
                PRODUCT_REGISTRATION_TYPEHASH,
                productId,
                ipfsDigest,
                metadataHash,
                commit,
                manufacturer,
                batchNo,
                batchSize,
                nonce,
                deadline
            )
        );
        bytes32 domainSeparator = keccak256(
            abi.encode(
                EIP712_DOMAIN_TYPEHASH,
                keccak256(bytes(EIP712_NAME)),
                keccak256(bytes(EIP712_VERSION)),
                block.chainid,
                address(this)
            )
        );
        return
            keccak256(abi.encodePacked("\x19\x01", domainSeparator, structHash));
    }

    /// @dev Product identifiers are sequential from 1, so a product exists iff 1 <= id <= count.
    function _requireRegistered(uint256 productId) private view {
        require(productId != 0 && productId <= _productCount, "Product not registered");
    }

    function getProductRecord(
        uint256 productId
    )
        external
        view
        returns (
            address manufacturer,
            bytes32 ipfsDigest,
            bytes32 metadataHash,
            bytes32 commit,
            bytes memory signature,
            uint256 batchNo,
            uint256 batchSize,
            uint256 nonce,
            uint256 deadline,
            uint256 registeredAt,
            uint256 blockNumber,
            ProductState state
        )
    {
        _requireRegistered(productId);
        RegistrationRecord storage record = registrationRecords[productId];
        return (
            record.manufacturer,
            record.ipfsDigest,
            record.metadataHash,
            record.commit,
            record.signature,
            record.batchNo,
            record.batchSize,
            record.nonce,
            record.deadline,
            record.registeredAt,
            record.blockNumber,
            record.state
        );
    }

    function verifyProduct(
        uint256 productId
    ) external view returns (RegistrationRecord memory) {
        return registrationRecords[productId];
    }

    function setProductState(
        uint256 productId,
        ProductState state
    ) external onlyRole(CERTIFIER_ROLE) {
        _requireRegistered(productId);
        RegistrationRecord storage record = registrationRecords[productId];
        record.state = state;
        emit ProductStateChanged(productId, state);
    }
}
