-- Load only in a new disposable database named semantic_fixture.
CREATE TABLE "HubDirectory" (
    "Tenant" char(3), "Code" char(3), "Zone" text NOT NULL,
    PRIMARY KEY ("Tenant", "Code")
);
CREATE TABLE "WaybillLedger" (
    "Tenant" char(3), "ParcelNo" integer, "Pickup" char(3) NOT NULL,
    "Destination" char(3), "Batch" text, "Qty" integer NOT NULL,
    PRIMARY KEY ("Tenant", "ParcelNo"),
    FOREIGN KEY ("Tenant", "Pickup") REFERENCES "HubDirectory" ("Tenant", "Code")
);
INSERT INTO "HubDirectory" VALUES
    ('A','X','East'),('A','Y','West'),('B','X','West'),('B','Y','East');
INSERT INTO "WaybillLedger" VALUES
    ('A',1,'X','Y','june',2),('A',2,'X','Y','june',2),('A',3,'Y','X','june',1),
    ('A',4,'Y','X','july',3),('A',5,'X','Y','july',1),('B',1,'X','Y','june',99);

-- A single-column identity at both ends of a functional inference path.
CREATE TABLE "Depot" ("Id" char(3) PRIMARY KEY);
CREATE TABLE "Route" ("Id" char(3) PRIMARY KEY, "Origin" char(3) NOT NULL REFERENCES "Depot");
INSERT INTO "Depot" VALUES ('X');
INSERT INTO "Route" VALUES ('A', 'X');
