const { ethers } = require("hardhat");
const fs = require("fs");
const path = require("path");

const contractsEnvPath = path.resolve(__dirname, "..", ".env");
const backendEnvPaths = [
  path.resolve(__dirname, "..", "..", "backend", ".env"),
  path.resolve(__dirname, "..", "..", ".env"),
];

function saveContractAddress(envPath, address) {
  const contents = fs.existsSync(envPath)
    ? fs.readFileSync(envPath, "utf8")
    : "";
  const addressLine = `CONTRACT_ADDRESS=${address}`;
  const updated = /^\s*CONTRACT_ADDRESS\s*=.*$/m.test(contents)
    ? contents.replace(/^\s*CONTRACT_ADDRESS\s*=.*$/m, addressLine)
    : `${contents}${contents && !contents.endsWith("\n") ? "\n" : ""}${addressLine}\n`;

  fs.writeFileSync(envPath, updated);
}

async function main() {
  console.log("Deploying AntiCounterfeit contract...");

  const [deployer] = await ethers.getSigners();
  const expectedAdmin = process.env.EXPECTED_DEPLOYER_ADDRESS
    || "0x6b622927bbaDF0cA5720ae7639Fe96F360A41d42";
  if (
    expectedAdmin &&
    ethers.getAddress(expectedAdmin) !== ethers.getAddress(deployer.address)
  ) {
    throw new Error(
      `Unexpected deployer ${deployer.address}; expected ${expectedAdmin}`,
    );
  }
  const AntiCounterfeit = await ethers.getContractFactory("AntiCounterfeit");
  const antiCounterfeit = await AntiCounterfeit.deploy();
  await antiCounterfeit.waitForDeployment();

  const address = await antiCounterfeit.getAddress();
  const network = await ethers.provider.getNetwork();
  const adminRole = await antiCounterfeit.ADMIN_ROLE();
  const certifierRole = await antiCounterfeit.CERTIFIER_ROLE();
  if (
    !(await antiCounterfeit.hasRole(adminRole, deployer.address)) ||
    !(await antiCounterfeit.hasRole(certifierRole, deployer.address))
  ) {
    throw new Error("The deployer was not granted ADMIN_ROLE and CERTIFIER_ROLE");
  }

  const deployedCode = await ethers.provider.getCode(address);
  if (deployedCode === "0x") {
    throw new Error(`Deployment returned an address without contract code: ${address}`);
  }

  saveContractAddress(contractsEnvPath, address);
  const updatedBackendEnvPaths = backendEnvPaths.filter((envPath) =>
    fs.existsSync(envPath)
  );
  for (const envPath of updatedBackendEnvPaths) {
    saveContractAddress(envPath, address);
  }

  console.log(`AntiCounterfeit deployed at ${address}`);
  console.log(`Network: ${network.name} (chain ID ${network.chainId})`);
  console.log(`Deployer/admin/certifier: ${deployer.address}`);
  console.log(`CONTRACT_ADDRESS saved to ${contractsEnvPath}`);
  for (const envPath of updatedBackendEnvPaths) {
    console.log(`CONTRACT_ADDRESS updated in ${envPath}`);
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
