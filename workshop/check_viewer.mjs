import { getIdentity } from "../cursor/identity.js";
import { readFileSync } from "node:fs";

const headers = JSON.parse(readFileSync(0, "utf8") || "{}");
const identity = await getIdentity(headers);
process.stdout.write(JSON.stringify({ verified: identity.verified === true }));
