"use strict";

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const md5 = process.argv[2];
if (!md5) {
  process.stderr.write("missing md5 input\n");
  process.exit(1);
}

const context = vm.createContext({ console, setTimeout, clearTimeout });
const sourcePath = path.join(__dirname, "douyin_sign.js");
vm.runInContext(fs.readFileSync(sourcePath, "utf8"), context);
if (typeof context.get_sign !== "function") {
  process.stderr.write("sign.js does not export get_sign\n");
  process.exit(1);
}

const signature = context.get_sign(md5);
if (!signature) {
  process.stderr.write("empty signature\n");
  process.exit(1);
}
process.stdout.write(String(signature));
