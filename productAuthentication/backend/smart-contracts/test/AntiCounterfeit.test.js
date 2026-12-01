const { expect } = require("chai");
const { ethers } = require("hardhat");

describe("AntiCounterfeit", function () {
  let contract;
  let deployer;
  let certifier;
  let manufacturer;
  let other;

  const MANUFACTURER_ROLE = ethers.keccak256(
    ethers.toUtf8Bytes("MANUFACTURER_ROLE"),
  );
  const ADMIN_ROLE = ethers.keccak256(ethers.toUtf8Bytes("ADMIN_ROLE"));
  const CERTIFIER_ROLE = ethers.keccak256(ethers.toUtf8Bytes("CERTIFIER_ROLE"));
  const registrationTypes = {
    ProductRegistration: [
      { name: "productId", type: "uint256" },
      { name: "ipfsDigest", type: "bytes32" },
      { name: "metadataHash", type: "bytes32" },
      { name: "commit", type: "bytes32" },
      { name: "manufacturer", type: "address" },
      { name: "batchNo", type: "uint256" },
      { name: "batchSize", type: "uint256" },
      { name: "nonce", type: "uint256" },
      { name: "deadline", type: "uint256" },
    ],
  };

  beforeEach(async function () {
    [deployer, certifier, manufacturer, other] = await ethers.getSigners();
    const AntiCounterfeit = await ethers.getContractFactory("AntiCounterfeit");
    contract = await AntiCounterfeit.deploy();
  });

  async function registerManufacturer(address = manufacturer.address) {
    await contract.registerManufacturer(
      address,
      ethers.keccak256(ethers.toUtf8Bytes("manufacturer-certificate")),
    );
  }

  async function registrationDomain() {
    const network = await ethers.provider.getNetwork();
    return {
      name: "AntiCounterfeit",
      version: "1",
      chainId: network.chainId,
      verifyingContract: await contract.getAddress(),
    };
  }

  async function signedRegistration(overrides = {}, domainOverrides = {}) {
    const block = await ethers.provider.getBlock("latest");
    const message = {
      productId: 1,
      ipfsDigest: ethers.keccak256(ethers.toUtf8Bytes("object")),
      metadataHash: ethers.keccak256(ethers.toUtf8Bytes("metadata")),
      commit: ethers.keccak256(ethers.toUtf8Bytes("commit")),
      manufacturer: manufacturer.address,
      batchNo: 7,
      batchSize: 10,
      nonce: 0,
      deadline: BigInt(block.timestamp + 600),
      ...overrides,
    };
    const signature = await manufacturer.signTypedData(
      { ...(await registrationDomain()), ...domainOverrides },
      registrationTypes,
      message,
    );
    return { message, signature };
  }

  async function submitRegistration(overrides = {}, domainOverrides = {}) {
    const { message, signature } = await signedRegistration(
      overrides,
      domainOverrides,
    );
    return contract.connect(other).registerProduct(
      message.productId,
      message.ipfsDigest,
      message.metadataHash,
      message.commit,
      message.manufacturer,
      message.batchNo,
      message.batchSize,
      message.nonce,
      message.deadline,
      signature,
    );
  }

  describe("deployer roles", function () {
    it("makes the deployer the sole initial admin and certifier", async function () {
      expect(
        await contract.hasRole(await contract.DEFAULT_ADMIN_ROLE(), deployer.address),
      ).to.equal(true);
      expect(await contract.hasRole(ADMIN_ROLE, deployer.address)).to.equal(true);
      expect(await contract.hasRole(CERTIFIER_ROLE, deployer.address)).to.equal(true);
      expect(
        await contract.hasRole(CERTIFIER_ROLE, certifier.address),
      ).to.equal(false);
    });

    it("does not allow generic role grants to bypass manufacturer registration", async function () {
      await expect(
        contract.grantRole(MANUFACTURER_ROLE, manufacturer.address),
      ).to.be.revertedWith("Use dedicated role function");
      expect(
        await contract.hasRole(MANUFACTURER_ROLE, manufacturer.address),
      ).to.equal(false);
    });

    it("allows only the default admin to rotate certifiers", async function () {
      await expect(contract.connect(other).addCertifier(certifier.address)).to.be.reverted;
      await expect(contract.addCertifier(certifier.address))
        .to.emit(contract, "CertifierAdded").withArgs(certifier.address);
      expect(await contract.hasRole(CERTIFIER_ROLE, certifier.address)).to.equal(true);
      expect(await contract.hasRole(ADMIN_ROLE, certifier.address)).to.equal(false);
      const certHash = ethers.keccak256(ethers.toUtf8Bytes("certificate"));
      await contract.connect(certifier).registerManufacturer(manufacturer.address, certHash);
      await expect(contract.removeCertifier(certifier.address))
        .to.emit(contract, "CertifierRemoved").withArgs(certifier.address);
      await expect(
        contract.connect(certifier).suspendManufacturer(manufacturer.address),
      ).to.be.reverted;
    });
  });

  describe("manufacturer lifecycle", function () {
    it("registers an address and certificate hash as an active manufacturer", async function () {
      const certHash = ethers.keccak256(ethers.toUtf8Bytes("certificate"));
      await expect(contract.registerManufacturer(manufacturer.address, certHash))
        .to.emit(contract, "ManufacturerRegistered")
        .withArgs(manufacturer.address, certHash);

      expect(await contract.manufacturerStatus(manufacturer.address)).to.equal(1);
      expect(await contract.manufacturerCertificateHash(manufacturer.address)).to.equal(
        certHash,
      );
      expect(
        await contract.hasRole(MANUFACTURER_ROLE, manufacturer.address),
      ).to.equal(true);
    });

    it("limits registration, suspension, and revocation to the certifier", async function () {
      await expect(
        contract.connect(other).registerManufacturer(
          manufacturer.address,
          ethers.keccak256(ethers.toUtf8Bytes("certificate")),
        ),
      ).to.be.reverted;
      await registerManufacturer();
      await expect(
        contract.connect(other).suspendManufacturer(manufacturer.address),
      ).to.be.reverted;
      await expect(
        contract.connect(other).revokeManufacturer(manufacturer.address),
      ).to.be.reverted;
    });

    it("suspends and can later reactivate a manufacturer", async function () {
      await registerManufacturer();
      const registeredBlock = await ethers.provider.getBlockNumber();
      await expect(contract.suspendManufacturer(manufacturer.address))
        .to.emit(contract, "ManufacturerSuspended")
        .withArgs(manufacturer.address);
      const suspendedBlock = await ethers.provider.getBlockNumber();

      expect(await contract.manufacturerStatus(manufacturer.address)).to.equal(2);
      expect(
        await contract.hasRole(MANUFACTURER_ROLE, manufacturer.address),
      ).to.equal(false);
      expect(
        await contract.isActiveManufacturerAt(manufacturer.address, registeredBlock),
      ).to.equal(true);
      expect(
        await contract.isActiveManufacturerAt(manufacturer.address, suspendedBlock),
      ).to.equal(false);

      await registerManufacturer();
      expect(await contract.manufacturerStatus(manufacturer.address)).to.equal(1);
      expect(
        await contract.hasRole(MANUFACTURER_ROLE, manufacturer.address),
      ).to.equal(true);
    });

    it("permanently revokes a manufacturer", async function () {
      await registerManufacturer();
      await contract.revokeManufacturer(manufacturer.address);

      expect(await contract.manufacturerStatus(manufacturer.address)).to.equal(3);
      expect(
        await contract.hasRole(MANUFACTURER_ROLE, manufacturer.address),
      ).to.equal(false);
      await expect(registerManufacturer()).to.be.revertedWith(
        "Manufacturer revoked",
      );
    });

    it("rejects zero addresses and empty certificate hashes", async function () {
      const certHash = ethers.keccak256(ethers.toUtf8Bytes("certificate"));
      await expect(
        contract.registerManufacturer(ethers.ZeroAddress, certHash),
      ).to.be.revertedWith("Invalid manufacturer address");
      await expect(
        contract.registerManufacturer(manufacturer.address, ethers.ZeroHash),
      ).to.be.revertedWith("Certificate hash is required");
    });
  });

  describe("EIP-712 product registration", function () {
    beforeEach(async function () {
      await registerManufacturer();
    });

    it("allows the manufacturer to sign and send the registration transaction", async function () {
      const { message, signature } = await signedRegistration();
      const tx = await contract.connect(manufacturer).registerProduct(
        message.productId, message.ipfsDigest, message.metadataHash,
        message.commit, message.manufacturer, message.batchNo, message.batchSize,
        message.nonce, message.deadline, signature,
      );
      const receipt = await tx.wait();
      expect(tx.from).to.equal(manufacturer.address);
      expect(receipt.status).to.equal(1);
      expect((await contract.getProductRecord(1)).manufacturer).to.equal(manufacturer.address);
    });

    it("stores the signed registration and exposes its stateless record", async function () {
      const { message } = await signedRegistration();
      const receipt = await (await submitRegistration()).wait();
      const event = receipt.logs
        .map((log) => {
          try {
            return contract.interface.parseLog(log);
          } catch {
            return null;
          }
        })
        .find((log) => log && log.name === "ProductRegistrationV2");

      expect(event.args.productId).to.equal(1);
      expect(event.args.manufacturer).to.equal(manufacturer.address);
      expect(await contract.nextProductId()).to.equal(2);
      expect(await contract.getTotalProducts()).to.equal(1);
      expect(await contract.nonces(manufacturer.address)).to.equal(1);
      expect(await contract.batchCount(manufacturer.address, 7)).to.equal(1);
      expect(await contract.metadataCount(message.metadataHash)).to.equal(1);

      const record = await contract.getProductRecord(1);
      expect(record.manufacturer).to.equal(manufacturer.address);
      expect(record.ipfsDigest).to.equal(message.ipfsDigest);
      expect(record.metadataHash).to.equal(message.metadataHash);
      expect(record.commit).to.equal(message.commit);
      expect(record.state).to.equal(0);
      expect(record.blockNumber).to.equal(receipt.blockNumber);
    });

    it("reads a registration via verifyProduct without sending a transaction", async function () {
      await submitRegistration();
      const blockNumber = await ethers.provider.getBlockNumber();
      const record = await contract.getProductRecord(1);
      const verificationRecord = await contract.verifyProduct(1);
      expect(verificationRecord.toArray()).to.deep.equal(record.toArray());
      expect((await contract.verifyProduct(999)).manufacturer).to.equal(ethers.ZeroAddress);
      expect(await ethers.provider.getBlockNumber()).to.equal(blockNumber);
    });

    it("rejects replayed, expired, wrong-chain, and wrong-contract signatures", async function () {
      await submitRegistration();
      await expect(
        submitRegistration({ productId: 2, nonce: 0 }),
      ).to.be.revertedWith("Invalid nonce");
      const block = await ethers.provider.getBlock("latest");
      await expect(
        submitRegistration({ productId: 2, nonce: 1, deadline: BigInt(block.timestamp - 1) }),
      ).to.be.revertedWith("Signature expired");
      await expect(
        submitRegistration({ productId: 2, nonce: 1 }, { chainId: 1 }),
      ).to.be.revertedWith("Invalid registration signature");
      await expect(
        submitRegistration({ productId: 2, nonce: 1 }, {
          verifyingContract: "0x0000000000000000000000000000000000000001",
        }),
      ).to.be.revertedWith("Invalid registration signature");
    });

    it("rejects registrations when the manufacturer is suspended", async function () {
      await contract.suspendManufacturer(manufacturer.address);
      await expect(submitRegistration()).to.be.revertedWith(
        "Not active manufacturer",
      );
    });

    it("allows only the certifier to change product state", async function () {
      await submitRegistration();
      await contract.setProductState(1, 2);
      expect((await contract.getProductRecord(1)).state).to.equal(2);
      await expect(
        contract.connect(other).setProductState(1, 1),
      ).to.be.reverted;
    });
  });
});
