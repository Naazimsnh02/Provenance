"""Generate the synthetic estate. PRD §11.

`make seed` / `python -m provenance.seed.generate` runs this end to end. It is
deliberately deterministic -- a fixed RNG seed plus deterministic document ids
-- so a re-run overwrites the same documents instead of duplicating them
(`Repository.put` is a Firestore `set`, not a `create`). That determinism is
also what makes the counts report meaningful: the percentages in the report
below are the percentages this module was told to produce, not a sample that
might have drifted.

The mess is the deliverable. Four sources project 2,000 canonical devices with
engineered disagreement (§11 bucket list below); 40 software titles generate
~28,000 raw installs across three normalization difficulties; people, entitlements,
contracts and custody carry the exception cases that make Phase 3's guardrails
and Phase 1's refusals demonstrable rather than asserted.
"""

from __future__ import annotations

import asyncio
import random
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from provenance.config import get_settings
from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.contracts import Contract
from provenance.models.custody import CustodyEvent
from provenance.models.entitlements import Entitlement, LicenseMetric
from provenance.models.facts import SourceSystem
from provenance.models.people import Person, Seat
from provenance.models.software import RawInstall, SoftwareTitle
from provenance.models.usage import UsageSignal
from provenance.store import Stores

SEED = 20260101  # fixed RNG seed: determinism is what makes re-runs idempotent
NOW = utc_now()

DEVICE_SOURCES: tuple[SourceSystem, ...] = (
    SourceSystem.INTUNE,
    SourceSystem.JAMF,
    SourceSystem.ENTRA,
    SourceSystem.SERVICENOW_CI,
)

NUM_DEVICES = 2000
CONCURRENCY = 64

MANUFACTURER_MODELS = [
    ("Dell", "Latitude 5420"),
    ("Dell", "OptiPlex 7090"),
    ("Dell", "Precision 3560"),
    ("HP", "EliteBook 840 G8"),
    ("HP", "ProDesk 600 G6"),
    ("Lenovo", "ThinkPad T14"),
    ("Lenovo", "ThinkCentre M90"),
    ("Lenovo", "ThinkPad X1 Carbon"),
    ("Apple", "MacBook Pro 14"),
    ("Apple", "MacBook Air M2"),
]

DEPTS = ["web", "db", "app", "file", "print", "auth", "vpn", "dc", "mail", "proxy"]
COST_CENTERS = [f"CC-{n}" for n in range(1001, 1021)]

FIRST_NAMES = [
    "Alex", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Jamie", "Avery",
    "Cameron", "Drew", "Emerson", "Finley", "Harper", "Kendall", "Logan",
    "Parker", "Quinn", "Reese", "Sage", "Skyler", "Blair", "Dana", "Elliot",
    "Frankie", "Gray", "Hayden", "Indigo", "Jules", "Kai", "Lane", "Marlowe",
    "Nico", "Oakley", "Peyton", "Robin", "Sam", "Tatum", "Val", "Wren", "Zion",
]
LAST_NAMES = [
    "Nguyen", "Patel", "Garcia", "Kim", "Smith", "Johnson", "Brown", "Davis",
    "Martinez", "Lopez", "Wilson", "Anderson", "Thomas", "Moore", "Jackson",
    "White", "Harris", "Clark", "Lewis", "Young", "Walker", "Hall", "Allen",
    "King", "Wright", "Scott", "Torres", "Nguyen", "Hill", "Green", "Adams",
]
DEPARTMENTS = ["Engineering", "Sales", "Finance", "HR", "IT", "Legal", "Marketing", "Operations"]

# 34 commercial titles + 6 non-commercial (OS components / drivers / freeware),
# 40 total per PRD §11. Each commercial entry cycles a LicenseMetric so the
# entitlement set can cover all nine without extra bookkeeping.
COMMERCIAL_TITLES = [
    ("Microsoft", "Office", "365 E3"),
    ("Microsoft", "Windows Server", "Datacenter"),
    ("Microsoft", "SQL Server", "Enterprise"),
    ("Microsoft", "Visio", "Professional"),
    ("Microsoft", "Project", "Professional"),
    ("Adobe", "Acrobat", "Pro DC"),
    ("Adobe", "Photoshop", "CC"),
    ("Adobe", "Creative Cloud", "All Apps"),
    ("Atlassian", "Jira", "Cloud"),
    ("Atlassian", "Confluence", "Data Center"),
    ("Slack", "Slack", "Business+"),
    ("Zoom", "Zoom Workplace", "Business"),
    ("Salesforce", "Sales Cloud", "Enterprise"),
    ("IBM", "WebSphere Application Server", "Network Deployment"),
    ("IBM", "Db2", "Advanced Enterprise"),
    ("Oracle", "Database", "Enterprise Edition"),
    ("Oracle", "WebLogic Server", "Enterprise Edition"),
    ("SAP", "Crystal Reports", "Server"),
    ("Autodesk", "AutoCAD", "2025"),
    ("Autodesk", "Revit", "2025"),
    ("Citrix", "Virtual Apps and Desktops", "Premium"),
    ("VMware", "vSphere", "Enterprise Plus"),
    ("Symantec", "Endpoint Protection", "SBE"),
    ("Tableau", "Tableau Desktop", "Creator"),
    ("Snowflake", "Snowflake", "Enterprise"),
    ("MathWorks", "MATLAB", "R2025a"),
    ("JetBrains", "IntelliJ IDEA", "Ultimate"),
    ("GitHub", "GitHub Enterprise", "Cloud"),
    ("Docker", "Docker Business", "2025"),
    ("Datadog", "Datadog", "Enterprise"),
    ("Splunk", "Splunk Enterprise", "2025"),
    ("Veeam", "Backup & Replication", "Enterprise Plus"),
    ("Nuance", "Dragon Professional", "v16"),
    ("Bentley Systems", "MicroStation", "2025"),
]
NON_COMMERCIAL_TITLES = [
    ("Microsoft", ".NET Runtime", None),
    ("Microsoft", "Visual C++ Redistributable", None),
    ("Microsoft", "Edge WebView2 Runtime", None),
    ("Intel", "Graphics Driver", None),
    ("Realtek", "Audio Driver", None),
    ("Oracle", "Java Runtime Environment", None),
]

# Rebrand / regional / obscure long-tail strings -- these deliberately have no
# alias anywhere in the two lists above, so neither the exact-alias nor the
# normalized-string deterministic stage can resolve them; only the Normalizer's
# residual (model) stage can.
LONG_TAIL_RAW_NAMES = [
    "Kingsoft WPS Office 2024", "WPS Office Premium", "Hangul Office NEO",
    "Foxit PDF Editor Suite Pro", "Nitro Pro 15 (fka PDF Complete)",
    "PolyBoard Pro-PP", "Wondershare Filmora X", "CyberLink PowerDirector 365",
    "Movavi Video Suite 2024", "Bandicam Screen Recorder",
    "1Password 8 for Business", "Keeper Password Manager Enterprise",
    "ManageEngine ServiceDesk Plus", "SolarWinds N-central",
    "Zoho One (formerly AdventNet)", "Freshworks Freshservice",
    "Corel VideoStudio Ultimate", "Corel WordPerfect Office (fka Corel Office)",
    "Ashampoo Office 2024", "SoftMaker Office NX Universal",
    "Trimble SketchUp Studio", "Graphisoft ARCHICAD 27",
    "Dassault Systemes SOLIDWORKS Premium", "Siemens NX (fka Unigraphics NX)",
    "PTC Creo Parametric", "Hexagon MSC Nastran",
    "Rhinoceros 3D (McNeel)", "Newtek LightWave 3D",
    "Global Mapper (Blue Marble Geographics)", "Esri ArcGIS Pro",
    "Kaspersky Endpoint Security for Business (fka AVP)",
    "Bitdefender GravityZone Business Security",
    "Trend Micro Apex One (fka OfficeScan)",
    "ESET PROTECT Enterprise", "Sophos Intercept X Advanced",
]

VENDOR_NAMES = sorted({pub for pub, *_ in COMMERCIAL_TITLES})

CUSTODY_VENDORS = ["Iron Mountain", "Sims Lifecycle Services", "ERI", "Redemtech", "Arrow ITAD"]


def _rng() -> random.Random:
    return random.Random(SEED)


def _hex_mac(rng: random.Random) -> str:
    return ":".join(f"{rng.randint(0, 255):02X}" for _ in range(6))


def _serial(rng: random.Random, idx: int) -> str:
    suffix = "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(4))
    return f"SN{idx:06d}{suffix}"


def _hw_uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128)))


def _hostnames_for(dept: str, idx: int) -> dict[str, str]:
    """Three naming conventions the same physical device wears across sources."""
    return {
        "conv1": f"prod-{dept}-{idx:03d}",
        "conv2": f"{dept}-server-prod-{idx}",
        "conv3": f"PROD-{dept.upper()}-{idx:03d}.acme.com",
    }


async def _gather_limited(coros: list, limit: int = CONCURRENCY) -> None:
    """Run coroutines with bounded concurrency.

    Sequential awaiting of ~40k writes would make `make seed` impractically
    slow against real Firestore; unbounded `gather` would open thousands of
    concurrent RPCs at once. A semaphore-bounded batch splits the difference.
    """
    sem = asyncio.Semaphore(limit)

    async def _run(coro):
        async with sem:
            return await coro

    await asyncio.gather(*[_run(c) for c in coros])


@dataclass
class DeviceRecord:
    """One row projected into `source_records/{source}/records/{id}`."""

    source: SourceSystem
    record_id: str
    payload: dict


@dataclass
class GeneratedDevices:
    records: list[DeviceRecord] = field(default_factory=list)
    bucket_counts: dict[str, int] = field(default_factory=dict)


def _base_payload(
    rng: random.Random,
    idx: int,
    hostname: str,
    serial: str,
    hw_uuid: str,
    manufacturer: str,
    model: str,
    macs: list[str],
    person_email: str | None,
    cost_center: str,
    asset_tag: str,
    purchase_date,
    last_seen_at,
) -> dict:
    return {
        "hostname": hostname,
        "serial_number": serial,
        "hardware_uuid": hw_uuid,
        "mac_addresses": macs,
        "manufacturer": manufacturer,
        "model": model,
        "assigned_user_email": person_email,
        "cost_center": cost_center,
        "asset_tag": asset_tag,
        "purchase_date": purchase_date.isoformat(),
        "last_seen_at": last_seen_at.isoformat(),
    }


def generate_devices(people: list[Person]) -> GeneratedDevices:
    rng = _rng()
    out = GeneratedDevices()
    people_emails = [p.email for p in people]

    # Mutually exclusive buckets partitioning the 2,000 canonical devices.
    # Treating them as non-overlapping keeps the generator (and the counts
    # report) tractable while still producing every case PRD §11 names.
    n_two_of_four = round(NUM_DEVICES * 0.30)
    n_three_hostnames = round(NUM_DEVICES * 0.15)
    n_hybrid_dup = round(NUM_DEVICES * 0.08)
    n_ghost = round(NUM_DEVICES * 0.05)
    n_reimaged = round(NUM_DEVICES * 0.03)
    n_rma = round(NUM_DEVICES * 0.02)
    n_cloned_vm = round(NUM_DEVICES * 0.01)
    n_clean = NUM_DEVICES - sum(
        [n_two_of_four, n_three_hostnames, n_hybrid_dup, n_ghost, n_reimaged, n_rma, n_cloned_vm]
    )

    buckets: list[str] = (
        ["clean"] * n_clean
        + ["two_of_four"] * n_two_of_four
        + ["three_hostnames"] * n_three_hostnames
        + ["hybrid_dup"] * n_hybrid_dup
        + ["ghost"] * n_ghost
        + ["reimaged"] * n_reimaged
        + ["rma"] * n_rma
        + ["cloned_vm"] * n_cloned_vm
    )
    rng.shuffle(buckets)

    # Pair up cloned-VM indices ahead of the main pass so each pair can share
    # one hardware_uuid across two otherwise-distinct hostnames/serials --
    # the template-clone case, decided before generation touches per-device
    # state so there is no later patch-up pass to get wrong.
    cloned_indices = [i for i, b in enumerate(buckets) if b == "cloned_vm"]
    clone_group_uuid: dict[int, str] = {}
    for a, b in zip(cloned_indices[::2], cloned_indices[1::2], strict=False):
        shared = _hw_uuid(random.Random(SEED + a))
        clone_group_uuid[a] = shared
        clone_group_uuid[b] = shared
    # An odd one out (shouldn't happen at these percentages, but be safe)
    # just gets its own uuid via the normal path below.

    idx = 0

    while idx < NUM_DEVICES:
        bucket = buckets[idx]
        dept = rng.choice(DEPTS)
        manufacturer, model = rng.choice(MANUFACTURER_MODELS)
        serial = _serial(rng, idx)
        hw_uuid = clone_group_uuid.get(idx) or _hw_uuid(rng)
        macs = [_hex_mac(rng)]
        person_email = rng.choice(people_emails) if rng.random() < 0.85 else None
        cost_center = rng.choice(COST_CENTERS)
        asset_tag = f"AT-{idx:06d}"
        purchase_date = NOW - timedelta(days=rng.randint(30, 1460))
        last_seen = NOW - timedelta(days=rng.randint(0, 5))
        hostnames = _hostnames_for(dept, idx)
        primary_hostname = hostnames["conv1"]

        if bucket == "clean":
            for source in DEVICE_SOURCES:
                payload = _base_payload(
                    rng, idx, primary_hostname, serial, hw_uuid, manufacturer, model,
                    macs, person_email, cost_center, asset_tag, purchase_date, last_seen,
                )
                out.records.append(DeviceRecord(source, f"{source.value}-dev-{idx:04d}", payload))

        elif bucket == "two_of_four":
            chosen = rng.sample(DEVICE_SOURCES, 2)
            for source in chosen:
                payload = _base_payload(
                    rng, idx, primary_hostname, serial, hw_uuid, manufacturer, model,
                    macs, person_email, cost_center, asset_tag, purchase_date, last_seen,
                )
                out.records.append(DeviceRecord(source, f"{source.value}-dev-{idx:04d}", payload))

        elif bucket == "three_hostnames":
            conv_cycle = ["conv1", "conv2", "conv3", "conv1"]
            for i, source in enumerate(DEVICE_SOURCES):
                payload = _base_payload(
                    rng, idx, hostnames[conv_cycle[i]], serial, hw_uuid, manufacturer, model,
                    macs, person_email, cost_center, asset_tag, purchase_date, last_seen,
                )
                out.records.append(DeviceRecord(source, f"{source.value}-dev-{idx:04d}", payload))

        elif bucket == "hybrid_dup":
            # Every source sees the device once, plus a second Entra device
            # object correlated by hardware_uuid/serial but a distinct record
            # id -- the hybrid-join duplicate PRD §16 calls out explicitly.
            for source in DEVICE_SOURCES:
                payload = _base_payload(
                    rng, idx, primary_hostname, serial, hw_uuid, manufacturer, model,
                    macs, person_email, cost_center, asset_tag, purchase_date, last_seen,
                )
                out.records.append(DeviceRecord(source, f"{source.value}-dev-{idx:04d}", payload))
            dup_payload = _base_payload(
                rng, idx, primary_hostname, serial, hw_uuid, manufacturer, model,
                macs, person_email, cost_center, asset_tag, purchase_date, last_seen,
            )
            out.records.append(
                DeviceRecord(SourceSystem.ENTRA, f"entra-dev-{idx:04d}-hybrid", dup_payload)
            )

        elif bucket == "ghost":
            payload = _base_payload(
                rng, idx, primary_hostname, serial, hw_uuid, manufacturer, model,
                macs, person_email, cost_center, asset_tag, purchase_date,
                NOW - timedelta(days=rng.randint(401, 900)),
            )
            out.records.append(
                DeviceRecord(
                    SourceSystem.SERVICENOW_CI, f"servicenow_ci-dev-{idx:04d}", payload
                )
            )

        elif bucket == "reimaged":
            old_hostname = f"legacy-{dept}-{idx:03d}"
            for i, source in enumerate(DEVICE_SOURCES):
                hostname = old_hostname if i == 0 else primary_hostname
                observed = purchase_date + timedelta(days=200) if i == 0 else last_seen
                payload = _base_payload(
                    rng, idx, hostname, serial, hw_uuid, manufacturer, model,
                    macs, person_email, cost_center, asset_tag, purchase_date, observed,
                )
                out.records.append(DeviceRecord(source, f"{source.value}-dev-{idx:04d}", payload))

        elif bucket == "rma":
            new_serial = _serial(rng, idx + NUM_DEVICES)
            for i, source in enumerate(DEVICE_SOURCES):
                s = serial if i == 0 else new_serial
                payload = _base_payload(
                    rng, idx, primary_hostname, s, hw_uuid, manufacturer, model,
                    macs, person_email, cost_center, asset_tag, purchase_date, last_seen,
                )
                out.records.append(DeviceRecord(source, f"{source.value}-dev-{idx:04d}", payload))

        elif bucket == "cloned_vm":
            for source in DEVICE_SOURCES:
                payload = _base_payload(
                    rng, idx, primary_hostname, serial, hw_uuid, "VMware", "Cloned VM Template",
                    macs, person_email, cost_center, asset_tag, purchase_date, last_seen,
                )
                out.records.append(DeviceRecord(source, f"{source.value}-dev-{idx:04d}", payload))

        out.bucket_counts[bucket] = out.bucket_counts.get(bucket, 0) + 1
        idx += 1

    return out


def generate_people() -> list[Person]:
    rng = _rng()
    people: list[Person] = []
    used_names: set[tuple[str, str]] = set()

    def _name() -> tuple[str, str]:
        while True:
            candidate = (rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES))
            if candidate not in used_names:
                used_names.add(candidate)
                return candidate

    def _make(
        status: str,
        worker_type: str,
        *,
        hire_days_ago: int | None,
        termination_days_ago: int | None = None,
        rehire_of: str | None = None,
    ) -> Person:
        first, last = _name()
        n = len(people)
        email = f"{first.lower()}.{last.lower()}{n}@acme.example"
        return Person(
            person_id=f"per_seed_{n:04d}",
            email=email,
            display_name=f"{first} {last}",
            employment_status=status,
            worker_type=worker_type,
            manager_id=None,
            department=rng.choice(DEPARTMENTS),
            cost_center=rng.choice(COST_CENTERS),
            hire_date=(NOW - timedelta(days=hire_days_ago)) if hire_days_ago is not None else None,
            termination_date=(
                (NOW - timedelta(days=termination_days_ago))
                if termination_days_ago is not None
                else None
            ),
            rehire_of_person_id=rehire_of,
        )

    # 20 straightforward leavers.
    for _ in range(20):
        people.append(
            _make(
                "terminated", "employee",
                hire_days_ago=rng.randint(400, 2000),
                termination_days_ago=rng.randint(5, 180),
            )
        )

    # 3 rehires: an original leaver plus a new active record pointing back at them.
    for _ in range(3):
        original = _make(
            "terminated", "employee",
            hire_days_ago=rng.randint(800, 2200),
            termination_days_ago=rng.randint(200, 600),
        )
        people.append(original)
        people.append(
            _make(
                "active", "employee",
                hire_days_ago=rng.randint(10, 150),
                rehire_of=original.person_id,
            )
        )

    # 2 contractor-to-FTE conversions: contract ends, FTE record starts.
    for _ in range(2):
        contractor = _make(
            "terminated", "contractor",
            hire_days_ago=rng.randint(300, 900),
            termination_days_ago=rng.randint(30, 120),
        )
        people.append(contractor)
        people.append(
            _make(
                "active", "employee",
                hire_days_ago=rng.randint(30, 120),
                rehire_of=contractor.person_id,
            )
        )

    # 1 internal transfer misfiled as a termination -- looks like a leaver in
    # HRIS but the department/cost-center trail is a transfer, not an exit.
    people.append(
        _make(
            "terminated", "employee",
            hire_days_ago=rng.randint(500, 1800),
            termination_days_ago=rng.randint(1, 60),
        )
    )

    # 5 on-leave, holding dormant seats.
    for _ in range(5):
        people.append(_make("on_leave", "employee", hire_days_ago=rng.randint(200, 1500)))

    # Remaining baseline population.
    while len(people) < 500:
        worker_type = rng.choices(
            ["employee", "contractor", "intern"], weights=[0.80, 0.15, 0.05]
        )[0]
        people.append(_make("active", worker_type, hire_days_ago=rng.randint(1, 3000)))

    return people[:500]


def generate_software_titles() -> tuple[list[SoftwareTitle], dict[str, list[str]]]:
    titles: list[SoftwareTitle] = []
    aliases_by_title: dict[str, list[str]] = {}
    metrics = list(LicenseMetric)

    for i, (publisher, product, edition) in enumerate(COMMERCIAL_TITLES):
        canonical = f"{publisher} {product} {edition}" if edition else f"{publisher} {product}"
        aliases = [canonical, f"{product} {edition}" if edition else product]
        title = SoftwareTitle(
            title_id=f"ttl_seed_{i:02d}",
            publisher=publisher,
            product=product,
            edition=edition,
            version_family=str(2024 + (i % 2)),
            is_commercial=True,
            license_metric=metrics[i % len(metrics)],
            aliases=aliases,
            mapping_confidence=1.0,
        )
        titles.append(title)
        aliases_by_title[title.title_id] = aliases

    for j, (publisher, product, _edition) in enumerate(NON_COMMERCIAL_TITLES):
        aliases = [f"{publisher} {product}", product]
        title = SoftwareTitle(
            title_id=f"ttl_seed_nc_{j:02d}",
            publisher=publisher,
            product=product,
            edition=None,
            is_commercial=False,
            license_metric=None,
            aliases=aliases,
            mapping_confidence=1.0,
        )
        titles.append(title)
        aliases_by_title[title.title_id] = aliases

    return titles, aliases_by_title


def generate_raw_installs(
    titles: list[SoftwareTitle],
    aliases_by_title: dict[str, list[str]],
    device_records: list[DeviceRecord],
    total: int = 28_000,
) -> list[RawInstall]:
    rng = _rng()
    commercial = [t for t in titles if t.is_commercial]
    non_commercial = [t for t in titles if not t.is_commercial]

    n_exact = round(total * 0.60)
    n_rule = round(total * 0.25)
    n_long_tail = total - n_exact - n_rule

    installs: list[RawInstall] = []
    if not device_records:
        return installs

    def _device_source_pair() -> tuple[SourceSystem, str]:
        rec = rng.choice(device_records)
        return rec.source, rec.record_id

    counter = 0

    # Exact-alias matches -- deterministic path, mostly commercial titles with
    # a slice of OS-component / driver / freeware installs mixed in so the
    # Normalizer has non-commercial noise to exclude from entitlement scope.
    for _ in range(n_exact):
        pool = non_commercial if rng.random() < 0.12 else commercial
        title = rng.choice(pool)
        alias = rng.choice(aliases_by_title[title.title_id])
        source, device_source_id = _device_source_pair()
        installs.append(
            RawInstall(
                raw_install_id=f"rin_seed_{counter:06d}",
                device_source_id=device_source_id,
                source=source,
                raw_name=alias,
                raw_publisher=title.publisher,
                raw_version=title.version_family,
                observed_at=NOW - timedelta(days=rng.randint(0, 120)),
            )
        )
        counter += 1

    # Rule-normalizable -- version numerals, arch and locale markers appended.
    arch_locale = ["x64", "x86", "en-us", "en-GB", "de-DE", "ja-JP"]
    for _ in range(n_rule):
        title = rng.choice(commercial)
        base = rng.choice(aliases_by_title[title.title_id])
        version = f"{rng.randint(1, 24)}.{rng.randint(0, 9)}.{rng.randint(0, 9999)}"
        marker = rng.choice(arch_locale)
        raw_name = f"{base} {version} {marker}"
        source, device_source_id = _device_source_pair()
        installs.append(
            RawInstall(
                raw_install_id=f"rin_seed_{counter:06d}",
                device_source_id=device_source_id,
                source=source,
                raw_name=raw_name,
                raw_publisher=title.publisher,
                raw_version=version,
                observed_at=NOW - timedelta(days=rng.randint(0, 120)),
            )
        )
        counter += 1

    # Genuine long tail -- obscure vendors, rebrands, regional products; no
    # alias anywhere in the catalogue, so only the model-backed residual stage
    # can resolve these.
    for _ in range(n_long_tail):
        raw_name = rng.choice(LONG_TAIL_RAW_NAMES)
        source, device_source_id = _device_source_pair()
        installs.append(
            RawInstall(
                raw_install_id=f"rin_seed_{counter:06d}",
                device_source_id=device_source_id,
                source=source,
                raw_name=raw_name,
                raw_publisher=None,
                raw_version=None,
                observed_at=NOW - timedelta(days=rng.randint(0, 120)),
            )
        )
        counter += 1

    return installs


def generate_entitlements(
    titles: list[SoftwareTitle], contracts: list[Contract]
) -> list[Entitlement]:
    rng = _rng()
    commercial = [t for t in titles if t.is_commercial]
    entitlements: list[Entitlement] = []

    for i, title in enumerate(commercial):
        contract = contracts[i % len(contracts)] if contracts else None
        metric = title.license_metric or LicenseMetric.PER_DEVICE
        entitlements.append(
            Entitlement(
                entitlement_id=f"ent_seed_{i:03d}",
                title_id=title.title_id,
                metric=metric,
                quantity=float(rng.randint(20, 500)),
                effective_from=NOW - timedelta(days=rng.randint(200, 800)),
                effective_to=NOW + timedelta(days=rng.randint(90, 700)),
                contract_id=contract.contract_id if contract else None,
                downgrade_rights=False,
                upgrade_rights=rng.random() < 0.3,
                virtualization_allowed=rng.random() < 0.8,
                sub_capacity_eligible=(metric == LicenseMetric.IBM_PVU),
                purchase_order_id=f"PO-{10000 + i}",
            )
        )

    # Seeded ILMT sub-capacity coverage gap: sub-capacity eligible but the
    # entitled quantity is deliberately thin against the estate (Position,
    # once built, is what turns this into a flagged shortfall).
    ilmt_title = next((t for t in commercial if t.publisher == "IBM"), commercial[0])
    entitlements.append(
        Entitlement(
            entitlement_id="ent_seed_ilmt_gap",
            title_id=ilmt_title.title_id,
            metric=LicenseMetric.IBM_PVU,
            quantity=70.0,
            effective_from=NOW - timedelta(days=400),
            effective_to=NOW + timedelta(days=365),
            downgrade_rights=False,
            sub_capacity_eligible=True,
            purchase_order_id="PO-ILMT-GAP-0001",
        )
    )

    # Downgrade-rights case.
    downgrade_title = next((t for t in commercial if t.publisher == "Microsoft"), commercial[0])
    entitlements.append(
        Entitlement(
            entitlement_id="ent_seed_downgrade",
            title_id=downgrade_title.title_id,
            metric=LicenseMetric.PER_DEVICE,
            quantity=150.0,
            effective_from=NOW - timedelta(days=300),
            effective_to=NOW + timedelta(days=400),
            downgrade_rights=True,
            purchase_order_id="PO-DOWNGRADE-0001",
        )
    )

    # Bundled-CAL case.
    cal_title = next(
        (t for t in commercial if "Windows Server" in t.product), commercial[0]
    )
    entitlements.append(
        Entitlement(
            entitlement_id="ent_seed_bundled_cal",
            title_id=cal_title.title_id,
            metric=LicenseMetric.NAMED_USER,
            quantity=100.0,
            effective_from=NOW - timedelta(days=250),
            effective_to=NOW + timedelta(days=500),
            bundled_cal_count=25,
            purchase_order_id="PO-BUNDLED-CAL-0001",
        )
    )

    return entitlements


def generate_contracts(titles: list[SoftwareTitle]) -> list[Contract]:
    rng = _rng()
    commercial = [t for t in titles if t.is_commercial]
    contracts: list[Contract] = []

    def _titles_for(i: int) -> list[str]:
        chunk = commercial[(i * 3) % len(commercial): (i * 3) % len(commercial) + 2]
        return [t.title_id for t in chunk] or [commercial[0].title_id]

    # 1 auto-renewing within 30 days.
    contracts.append(
        Contract(
            contract_id="con_seed_00",
            vendor=rng.choice(VENDOR_NAMES),
            title_ids=_titles_for(0),
            start_date=NOW - timedelta(days=335),
            end_date=NOW + timedelta(days=rng.randint(5, 29)),
            auto_renews=True,
            notice_period_days=30,
            annual_value_usd=round(rng.uniform(50_000, 400_000), 2),
            seat_count=rng.randint(50, 500),
        )
    )

    # 3 inside a renewal decision window: end_date - notice_period - 30 <= now.
    for i in range(1, 4):
        notice = rng.randint(30, 60)
        # window opens `notice + 30` days before end_date; place end_date just
        # inside that horizon so `decision_window_opens_at <= NOW < end_date`.
        end_date = NOW + timedelta(days=rng.randint(5, notice + 25))
        contracts.append(
            Contract(
                contract_id=f"con_seed_{i:02d}",
                vendor=rng.choice(VENDOR_NAMES),
                title_ids=_titles_for(i),
                start_date=end_date - timedelta(days=365),
                end_date=end_date,
                auto_renews=rng.random() < 0.4,
                notice_period_days=notice,
                annual_value_usd=round(rng.uniform(20_000, 300_000), 2),
                seat_count=rng.randint(20, 400),
            )
        )

    # Remaining 11 contracts, ordinary spread, outside any decision window.
    for i in range(4, 15):
        contracts.append(
            Contract(
                contract_id=f"con_seed_{i:02d}",
                vendor=rng.choice(VENDOR_NAMES),
                title_ids=_titles_for(i),
                start_date=NOW - timedelta(days=rng.randint(30, 400)),
                end_date=NOW + timedelta(days=rng.randint(200, 900)),
                auto_renews=rng.random() < 0.3,
                notice_period_days=rng.randint(30, 90),
                annual_value_usd=round(rng.uniform(10_000, 250_000), 2),
                seat_count=rng.randint(10, 300),
            )
        )

    return contracts


#: Subscription-metered titles from `COMMERCIAL_TITLES`, by their generated
#: `title_id` -- Steward's seat pool. Indices: 7 Adobe Creative Cloud,
#: 8 Jira, 9 Confluence, 10 Slack, 11 Zoom, 12 Salesforce, 27 GitHub.
SEAT_MONTHLY_COST: dict[str, float] = {
    "ttl_seed_07": 79.99,
    "ttl_seed_08": 15.00,
    "ttl_seed_09": 11.00,
    "ttl_seed_10": 15.00,
    "ttl_seed_11": 20.00,
    "ttl_seed_12": 175.00,
    "ttl_seed_27": 21.00,
}
SEAT_TITLE_IDS = list(SEAT_MONTHLY_COST)

#: Not in `COMMERCIAL_TITLES` -- a break-glass title that exists only to make
#: `ProtectedTitles.is_protected`'s marker match demonstrable in the seed
#: data, per PRD §6.5's guardrail that this must never be code Steward can
#: talk itself past.
PROTECTED_TITLE_ID = "ttl_seed_admin_console"


@dataclass
class SeedSeats:
    seats: list[Seat] = field(default_factory=list)
    signals: list[UsageSignal] = field(default_factory=list)
    extra_titles: list[SoftwareTitle] = field(default_factory=list)


def generate_seats(people: list[Person]) -> SeedSeats:
    """PRD §6.5's four demonstrable Steward cases, plus a baseline of ordinary
    active seats so a sweep has real signal, not only exceptions.

    `UsageSignal.source` is recorded as `OKTA` for every signal regardless of
    `kind` -- the seed estate has no per-vendor `SourceSystem` value, and the
    signal's `kind` (not its `source`) is what `dormancy_score` reasons about.
    """
    rng = _rng()
    out = SeedSeats()

    protected_title = SoftwareTitle(
        title_id=PROTECTED_TITLE_ID,
        publisher="Acme IT",
        product="Acme Global Admin Console",
        is_commercial=True,
        license_metric=LicenseMetric.SUBSCRIPTION_SEAT,
        aliases=["Acme Global Admin Console"],
    )
    out.extra_titles.append(protected_title)

    active_employees = [
        p for p in people if p.employment_status == "active" and p.worker_type == "employee"
    ]
    on_leave = [p for p in people if p.employment_status == "on_leave"]

    counter = 0

    def _seat_id() -> str:
        nonlocal counter
        sid = f"sea_seed_{counter:04d}"
        counter += 1
        return sid

    def _signal(seat_id: str, kind: str, days_ago: int) -> UsageSignal:
        return UsageSignal(
            seat_id=seat_id,
            kind=kind,
            source=SourceSystem.OKTA,
            observed_at=NOW - timedelta(days=days_ago),
        )

    # 1. High-confidence dormant: a real vendor-usage-API signal, stale well
    #    past the 60-day floor. Steward should auto-suspend this one.
    dormant_person = active_employees[0]
    dormant_seat = Seat(
        seat_id=_seat_id(),
        title_id="ttl_seed_10",
        person_id=dormant_person.person_id,
        assigned_at=NOW - timedelta(days=400),
        last_active_at=NOW - timedelta(days=150),
        activity_source=SourceSystem.OKTA,
        monthly_cost_usd=SEAT_MONTHLY_COST["ttl_seed_10"],
    )
    out.seats.append(dormant_seat)
    out.signals.append(_signal(dormant_seat.seat_id, "vendor_usage_api", 150))

    # 2. Same staleness, but the person is on_leave -- the guardrail must
    #    block this regardless of how dormant the seat looks.
    leave_person = on_leave[0]
    leave_seat = Seat(
        seat_id=_seat_id(),
        title_id="ttl_seed_11",
        person_id=leave_person.person_id,
        assigned_at=NOW - timedelta(days=300),
        last_active_at=NOW - timedelta(days=200),
        activity_source=SourceSystem.OKTA,
        monthly_cost_usd=SEAT_MONTHLY_COST["ttl_seed_11"],
    )
    out.seats.append(leave_seat)
    out.signals.append(_signal(leave_seat.seat_id, "vendor_usage_api", 200))

    # 3. Same staleness, but the title is break-glass -- the marker guardrail
    #    must block this one too, independent of employment status.
    admin_person = active_employees[1]
    admin_seat = Seat(
        seat_id=_seat_id(),
        title_id=PROTECTED_TITLE_ID,
        person_id=admin_person.person_id,
        assigned_at=NOW - timedelta(days=500),
        last_active_at=NOW - timedelta(days=180),
        activity_source=SourceSystem.OKTA,
        monthly_cost_usd=0.0,
    )
    out.seats.append(admin_seat)
    out.signals.append(_signal(admin_seat.seat_id, "vendor_usage_api", 180))

    # 4. No usage signal at all, assigned recently -- below the 90-day floor
    #    for a signal-less seat, so this must stay low-confidence, not
    #    dormant. No UsageSignal is created for this seat on purpose.
    young_person = active_employees[2]
    young_seat = Seat(
        seat_id=_seat_id(),
        title_id="ttl_seed_09",
        person_id=young_person.person_id,
        assigned_at=NOW - timedelta(days=10),
        last_active_at=None,
        monthly_cost_usd=SEAT_MONTHLY_COST["ttl_seed_09"],
    )
    out.seats.append(young_seat)

    # 5. No usage signal at all, assigned long ago -- past the 90-day floor,
    #    so this one IS high-confidence dormant despite having no signal.
    old_unsignaled_person = active_employees[3]
    old_unsignaled_seat = Seat(
        seat_id=_seat_id(),
        title_id="ttl_seed_08",
        person_id=old_unsignaled_person.person_id,
        assigned_at=NOW - timedelta(days=200),
        last_active_at=None,
        monthly_cost_usd=SEAT_MONTHLY_COST["ttl_seed_08"],
    )
    out.seats.append(old_unsignaled_seat)

    # Baseline: ordinary recently-active seats, one each for the next 40
    # active employees, so a sweep has real non-dormant signal to skip past.
    for person in active_employees[4:44]:
        title_id = rng.choice(SEAT_TITLE_IDS)
        days_ago = rng.randint(0, 20)
        seat = Seat(
            seat_id=_seat_id(),
            title_id=title_id,
            person_id=person.person_id,
            assigned_at=NOW - timedelta(days=rng.randint(30, 700)),
            last_active_at=NOW - timedelta(days=days_ago),
            activity_source=SourceSystem.OKTA,
            monthly_cost_usd=SEAT_MONTHLY_COST[title_id],
        )
        out.seats.append(seat)
        out.signals.append(_signal(seat.seat_id, "sso_login", days_ago))

    return out


@dataclass
class CustodyBundle:
    assets: list[Asset]
    events: list[CustodyEvent]
    valid_certs: int = 0
    broken_chains: int = 0


def generate_custody(total: int = 40, valid: int = 5, broken: int = 3) -> CustodyBundle:
    rng = _rng()
    assets: list[Asset] = []
    events: list[CustodyEvent] = []
    event_counter = 0

    for i in range(total):
        manufacturer, model = rng.choice(MANUFACTURER_MODELS)
        serial = f"DISP-{i:04d}-{''.join(rng.choice('ABCDEFGH23456789') for _ in range(4))}"
        occurred_base = NOW - timedelta(days=rng.randint(10, 90))

        if i < valid:
            state = AssetLifecycleState.DISPOSED
        elif i < valid + broken:
            state = AssetLifecycleState.DISPOSED
        else:
            state = AssetLifecycleState.AWAITING_DISPOSAL

        asset = Asset(
            asset_id=f"ast_seed_disposal_{i:03d}",
            serial_number=serial,
            hardware_uuid=_hw_uuid(rng),
            manufacturer=manufacturer,
            model=model,
            lifecycle_state=state,
            cost_center=rng.choice(COST_CENTERS),
            last_seen_at=occurred_base,
        )
        assets.append(asset)
        vendor = rng.choice(CUSTODY_VENDORS)

        if i < valid:
            # Full, well-formed chain ending in a certified destruction.
            chain = [
                "collected", "in_transit", "received_by_vendor", "sanitized",
                "destruction_certified",
            ]
            for step, kind in enumerate(chain):
                events.append(
                    CustodyEvent(
                        event_id=f"cus_seed_{event_counter:04d}",
                        asset_id=asset.asset_id,
                        kind=kind,
                        occurred_at=occurred_base + timedelta(days=step * 2),
                        actor="itad-coordinator@acme.example",
                        vendor=vendor,
                        sanitization_method="purge" if kind == "sanitized" else None,
                        certificate_ref=f"CERT-{asset.asset_id[-8:]}"
                        if kind == "destruction_certified"
                        else None,
                        recovered_value_usd=round(rng.uniform(0, 250), 2)
                        if kind == "destruction_certified"
                        else None,
                        weight_kg=round(rng.uniform(1.5, 4.0), 2) if kind == "sanitized" else None,
                    )
                )
                event_counter += 1
        elif i < valid + broken:
            # Deliberately skips `in_transit` and `received_by_vendor` -- the
            # gap `find_chain_gaps()` (Phase 1F) exists to catch.
            for step, kind in enumerate(["collected", "sanitized"]):
                events.append(
                    CustodyEvent(
                        event_id=f"cus_seed_{event_counter:04d}",
                        asset_id=asset.asset_id,
                        kind=kind,
                        occurred_at=occurred_base + timedelta(days=step * 5),
                        actor="itad-coordinator@acme.example",
                        vendor=vendor,
                        sanitization_method="clear" if kind == "sanitized" else None,
                    )
                )
                event_counter += 1
        else:
            # Early-stage: nothing yet, or just collected.
            if rng.random() < 0.5:
                events.append(
                    CustodyEvent(
                        event_id=f"cus_seed_{event_counter:04d}",
                        asset_id=asset.asset_id,
                        kind="collected",
                        occurred_at=occurred_base,
                        actor="itad-coordinator@acme.example",
                        vendor=vendor,
                    )
                )
                event_counter += 1

    return CustodyBundle(assets=assets, events=events, valid_certs=valid, broken_chains=broken)


async def generate(stores: Stores) -> dict:
    """Populate every seeded collection and return a counts report."""

    people = generate_people()
    titles, aliases_by_title = generate_software_titles()
    devices = generate_devices(people)
    installs = generate_raw_installs(titles, aliases_by_title, devices.records)
    contracts = generate_contracts(titles)
    entitlements = generate_entitlements(titles, contracts)
    custody = generate_custody()
    seats = generate_seats(people)

    await _gather_limited([stores.people.put(p) for p in people])
    await _gather_limited([stores.titles.put(t) for t in [*titles, *seats.extra_titles]])
    await _gather_limited([stores.contracts.put(c) for c in contracts])
    await _gather_limited([stores.entitlements.put(e) for e in entitlements])
    await _gather_limited([stores.raw_installs.put(r) for r in installs])
    await _gather_limited(
        [
            stores.source_records.put(rec.source, rec.record_id, rec.payload)
            for rec in devices.records
        ]
    )
    await _gather_limited([stores.assets.put(a) for a in custody.assets])
    await _gather_limited([stores.custody.put(e) for e in custody.events])
    await _gather_limited([stores.seats.put(s) for s in seats.seats])
    await _gather_limited([stores.usage_signals.put(s) for s in seats.signals])

    device_source_counts = {source.value: 0 for source in DEVICE_SOURCES}
    for rec in devices.records:
        device_source_counts[rec.source.value] += 1

    report = {
        "devices": {
            "canonical_total": NUM_DEVICES,
            "source_records_total": len(devices.records),
            "by_source": device_source_counts,
            "buckets": devices.bucket_counts,
            "bucket_pct": {
                k: round(100 * v / NUM_DEVICES, 1) for k, v in devices.bucket_counts.items()
            },
        },
        "software": {
            "titles_total": len(titles),
            "commercial_titles": sum(1 for t in titles if t.is_commercial),
            "non_commercial_titles": sum(1 for t in titles if not t.is_commercial),
            "raw_installs_total": len(installs),
        },
        "entitlements": {
            "total": len(entitlements),
            "metrics_covered": sorted({e.metric.value for e in entitlements}),
        },
        "people": {"total": len(people)},
        "contracts": {"total": len(contracts)},
        "seats": {"total": len(seats.seats), "usage_signals": len(seats.signals)},
        "custody": {
            "assets_awaiting_disposal": len(custody.assets),
            "valid_certificates": custody.valid_certs,
            "broken_chains": custody.broken_chains,
            "events_total": len(custody.events),
        },
    }
    return report


def _print_report(report: dict) -> None:
    print("=== Provenance seed report (PRD §11) ===")
    d = report["devices"]
    print(
        f"Devices: {d['canonical_total']} canonical -> "
        f"{d['source_records_total']} source records"
    )
    for source, count in d["by_source"].items():
        print(f"  {source:16s} {count}")
    print("  buckets:")
    for bucket, count in sorted(d["buckets"].items()):
        print(f"    {bucket:18s} {count:4d}  ({d['bucket_pct'][bucket]}%)")

    s = report["software"]
    print(
        f"Software: {s['titles_total']} titles "
        f"({s['commercial_titles']} commercial, {s['non_commercial_titles']} non-commercial), "
        f"{s['raw_installs_total']} raw installs"
    )

    e = report["entitlements"]
    print(f"Entitlements: {e['total']} total, metrics covered: {', '.join(e['metrics_covered'])}")

    print(f"People: {report['people']['total']}")
    print(f"Contracts: {report['contracts']['total']}")
    print(
        f"Seats: {report['seats']['total']} "
        f"({report['seats']['usage_signals']} usage signals)"
    )

    c = report["custody"]
    print(
        f"Custody: {c['assets_awaiting_disposal']} assets awaiting disposal "
        f"({c['valid_certificates']} valid certificates, {c['broken_chains']} broken chains), "
        f"{c['events_total']} custody events"
    )


async def main() -> None:
    settings = get_settings()
    stores = Stores.build(settings)
    try:
        report = await generate(stores)
    finally:
        await stores.close()
    _print_report(report)


if __name__ == "__main__":
    asyncio.run(main())
