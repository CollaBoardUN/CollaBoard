const fs = require("fs");

const topology = process.env.R3_TOPOLOGY || "pss";
if (!["pss", "single"].includes(topology)) quit(2);
const hosts = topology === "single"
    ? ["pixels-nosqldb:27017"]
    : ["pixels-nosqldb:27017", "mongo-node-2:27017", "mongo-node-3:27017"];
const action = process.env.R3_ACTION;
const statePath = "/state/replica-set-id";
const writeConcern = { w: "majority", j: true, wtimeout: 5000 };
const admin = {
    db: "admin",
    user: process.env.MONGO_ROOT_USER,
    password: process.env.MONGO_ROOT_PASSWORD,
};
const chat = {
    db: "chat",
    user: process.env.CHAT_MONGO_USER,
    password: process.env.CHAT_MONGO_PASSWORD,
};
const pixels = {
    db: "collaboard_pixels",
    user: process.env.PIXELS_MONGO_USER,
    password: process.env.PIXELS_MONGO_PASSWORD,
};

function check(condition, message) {
    if (!condition) {
        const error = new Error(message);
        error.r3Message = message;
        throw error;
    }
}

function connect(account, host) {
    const credentials = account
        ? encodeURIComponent(account.user) + ":" + encodeURIComponent(account.password) + "@"
        : "";
    const topology = host ? "directConnection=true&readPreference=secondaryPreferred" : "replicaSet=rs0&retryWrites=true";
    const database = account ? account.db : "admin";
    return new Mongo(`mongodb://${credentials}${host || hosts.join(",")}/${database}?authSource=${database}&${topology}&serverSelectionTimeoutMS=3000&connectTimeoutMS=2000&socketTimeoutMS=12000`);
}

function until(seconds, message, probe) {
    const deadline = Date.now() + seconds * 1000;
    do {
        try {
            const result = probe();
            if (result) return result;
        } catch (error) {
            // A permanent configuration or authentication error should fail now.
            if (error.r3Message || error.code === 13 || error.code === 18) throw error;
        }
        sleep(1000);
    } while (Date.now() < deadline);
    check(false, message);
}

function command(connection, database, query) {
    return connection.getDB(database).runCommand(query);
}

function validateConfig(config) {
    check(config._id === "rs0" && config.members.length === hosts.length &&
        config.members.every(member => hosts[member._id] === member.host &&
            member.votes === 1 && member.priority === 1 && !member.arbiterOnly &&
            !member.hidden && !member.newlyAdded && Number(member.secondaryDelaySecs ?? 0) === 0) &&
        config.settings.electionTimeoutMillis === 3000 &&
        config.settings.heartbeatIntervalMillis === 2000 &&
        config.writeConcernMajorityJournalDefault === true,
    "rs0 tiene miembros, votación o parámetros incompatibles");
    return config.settings.replicaSetId.toHexString();
}

function verifyApp(connection, account) {
    const user = command(connection, "admin", { usersInfo: { user: account.user, db: account.db } }).users[0];
    check(user && user.roles.length === 1 && user.roles[0].role === "readWrite" &&
        user.roles[0].db === account.db, `rol inválido para ${account.db}`);
}

function expectedDenied(connection, database, query) {
    try {
        command(connection, database, query);
    } catch (error) {
        check(error.code === 13, `se esperaba Unauthorized en ${database}`);
        return;
    }
    check(false, `acceso no autorizado permitido en ${database}`);
}

function probeApp(connection, database) {
    const other = database === "chat" ? "collaboard_pixels" : "chat";
    const result = command(connection, database, { find: "r3_smoke", filter: {}, limit: 1 });
    check(result.ok === 1, `lectura propia falló en ${database}`);
    for (const denied of [other, "admin"]) {
        expectedDenied(connection, denied, { find: "r3_smoke", filter: {}, limit: 1 });
        // An empty multi-update performs no write even if permissions are wrong.
        expectedDenied(connection, denied, { update: "r3_smoke", updates: [
            { q: { $expr: { $eq: [1, 0] } }, u: { $set: { test: true } }, multi: true },
        ] });
    }
    print(`R3 RBAC ${database}: lectura propia; lectura y escritura cruzadas y administrativas denegadas`);
}

function bootstrap() {
    const users = [admin, chat, pixels].map(account => account.user);
    check(users.every(Boolean) && new Set(users).size === 3 && admin.password &&
        [chat, pixels].every(account => /^[A-Za-z0-9._~-]+$/.test(account.user || "") &&
            /^[A-Za-z0-9._~-]+$/.test(account.password || "")) &&
        new Set([admin.password, chat.password, pixels.password]).size === 3,
    "use tres usuarios y contraseñas distintos; las credenciales de las APIs deben ser seguras para URI");

    const recordedId = fs.existsSync(statePath) ? fs.readFileSync(statePath, "utf8").trim() : null;
    const direct = hosts.map(host => connect(null, host));
    const state = direct.map(node => command(node, "admin", { hello: 1 }));
    check(state.every(hello => hello.setName === "rs0" || (!hello.setName && hello.isreplicaset === true)),
        "se detectó un mongod standalone o de otro Replica Set");
    check(recordedId === null || state.every(hello => hello.setName === "rs0"),
        "un miembro de un conjunto registrado perdió su configuración");
    const seed = connect(admin, hosts[0]);
    if (state.every(hello => !hello.setName)) {
        const members = hosts.map((host, _id) => ({ _id, host, votes: 1, priority: 1 }));
        const result = command(seed, "admin", { replSetInitiate: {
            _id: "rs0", members, settings: { electionTimeoutMillis: 3000 },
            writeConcernMajorityJournalDefault: true,
        } });
        check(result.ok === 1, "rs.initiate falló");
        print("R3 rs0: configuración inicial aceptada");
    } else {
        check(state[0].setName === "rs0", "semilla sin configurar con otros miembros ya inicializados");
        const existing = command(seed, "admin", { replSetGetConfig: 1 }).config;
        const existingId = validateConfig(existing);
        check(recordedId === null || existingId === recordedId, "identidad de rs0 incompatible");
        print("R3 rs0: configuración existente verificada");
    }

    const primary = until(145, "no apareció la topología esperada con un PRIMARY sano", () => {
        const connection = connect(admin);
        const status = command(connection, "admin", { replSetGetStatus: 1 });
        const members = status.members.filter(member => member.health === 1);
        if (members.filter(member => member.stateStr === "PRIMARY").length !== 1 ||
            members.filter(member => member.stateStr === "SECONDARY").length !== hosts.length - 1) return null;
        return connection;
    });
    const verifiedIds = hosts.map(host => {
        const connection = connect(admin, host);
        return validateConfig(command(connection, "admin", { replSetGetConfig: 1 }).config);
    });
    check(new Set(verifiedIds).size === 1 && (recordedId === null || verifiedIds[0] === recordedId),
        "los miembros no comparten la identidad registrada de rs0");
    const defaults = command(primary, "admin", { getDefaultRWConcern: 1 });
    check(defaults.defaultWriteConcern?.w === "majority", "el Write Concern efectivo por defecto no es majority");

    for (const account of [chat, pixels]) {
        const existing = command(primary, "admin", { usersInfo: { user: account.user, db: account.db } }).users;
        if (!existing.length) {
            const result = command(primary, account.db, {
                createUser: account.user, pwd: account.password,
                roles: [{ role: "readWrite", db: account.db }], writeConcern,
            });
            check(result.ok === 1 && !result.writeConcernError, `creación de usuario sin confirmar en ${account.db}`);
        }
        verifyApp(primary, account);
        probeApp(connect(account), account.db);
    }
    for (const node of direct) {
        expectedDenied(node, "admin", { replSetGetStatus: 1 });
    }
    print(`R3 autenticación: los ${hosts.length} miembros niegan administración sin credenciales`);
    if (recordedId === null) {
        fs.writeFileSync(statePath + ".new", verifiedIds[0] + "\n", { mode: 0o600 });
        fs.renameSync(statePath + ".new", statePath);
    }
    const status = command(primary, "admin", { replSetGetStatus: 1 });
    check(status.members.filter(member => member.health === 1 && member.stateStr === "PRIMARY").length === 1 &&
        status.members.filter(member => member.health === 1 && member.stateStr === "SECONDARY").length === hosts.length - 1,
    "el conjunto cambió de estado durante el bootstrap; vuelva a ejecutarlo");
    for (const member of status.members) print(`R3 ${member.name}: ${member.stateStr}`);
    print(`R3 rs0: replicaSetId=${verifiedIds[0]}, elección 3000 ms, ${hosts.length} votantes, journal majority`);
}

function smoke() {
    const id = new ObjectId();
    for (const account of [chat, pixels]) {
        const connection = connect(account);
        probeApp(connection, account.db);
        const result = command(connection, account.db, {
            insert: "r3_smoke", documents: [{ _id: id, source: "prompt04" }], writeConcern,
        });
        check(result.ok === 1 && result.n === 1 && !result.writeConcernError && !result.writeErrors,
            `escritura majority sin confirmar en ${account.db}`);
        for (const host of hosts) {
            const node = connect(account, host);
            until(12, `escritura de ${account.db} no replicada en ${host}`, () => {
                const read = command(node, account.db, { find: "r3_smoke", filter: { _id: id }, readConcern: { level: "majority" } });
                return read.cursor.firstBatch.length === 1;
            });
            print(`R3 smoke ${account.db}: escritura confirmada y presente en ${host}`);
        }
    }
}

try {
    if (action === "bootstrap") {
        bootstrap();
    } else if (action === "smoke") {
        smoke();
    } else {
        const database = action === "chat" ? "chat" : "collaboard_pixels";
        const result = new Mongo(process.env.R3_PROBE_URI);
        probeApp(result, database);
    }
} catch (error) {
    // Avoid printing exceptions, commands or connections that could contain credentials.
    print("R3 ERROR: " + (error.r3Message || error.codeName || error.name || "error de MongoDB"));
    quit(1);
}
