import { getIdentity } from "../cursor/identity.js";
import { readFileSync } from "node:fs";

const headers = JSON.parse(readFileSync(0, "utf8") || "{}");
const identity = await getIdentity(headers);

function deskOwner(viewer) {
  if (viewer.verified !== true || viewer.kind !== "person") return false;
  if (viewer.appVisibility === "team" && viewer.teamRole === "admin") return true;
  if (viewer.appVisibility === "private") return true;
  return false;
}

process.stdout.write(JSON.stringify({
  verified: identity.verified === true,
  owner: deskOwner(identity),
}));
