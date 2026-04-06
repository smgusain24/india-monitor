"""Seed the district_aliases table with known name variants.

What this script does
----------------------
1. Inserts 60+ hardcoded well-known aliases (renames, colonial names, common
   misspellings) via exact lgd_districts lookups.
2. Auto-generates suffix/prefix variants (removes " District", " Zila", etc.)
   for every canonical district name using rapidfuzz.
3. Populates district_history with major boundary change events since 2001.

All inserts use ON CONFLICT DO NOTHING — safe to re-run on an already-seeded
database.

Usage
-----
    python -m ingestion.scripts.seed_aliases

Prerequisites
-------------
- lgd_districts table must be populated (run seed_lgd.py first).
- district_aliases table must exist (migration 002_district_aliases.sql).
- district_history table must exist (migration 003_district_history.sql or
  equivalent, if those migrations have been applied).

NOTE: The hardcoded alias list is a starter set.  Add more entries as
unmatched_districts.log surfaces new variants from real data.
"""

from __future__ import annotations

import os
import sys

_REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
sys.path.insert(0, _REPO_ROOT)

from dotenv import load_dotenv

from ingestion.lib.db import get_connection

load_dotenv()

# ---------------------------------------------------------------------------
# Hardcoded alias dictionary
# format: { "alias_lowercase": "canonical district name in lgd_districts" }
#
# The canonical name on the right MUST match district_name in lgd_districts
# (case-insensitive comparison is used when resolving).
#
# Organised by category for maintainability.
# ---------------------------------------------------------------------------
_MANUAL_ALIASES: dict[str, str] = {
    # ---- Colonial/historical city renames ----
    "bangalore": "Bengaluru",
    "bangalore urban": "Bengaluru Urban",
    "bangalore rural": "Bengaluru Rural",
    "bombay": "Mumbai",
    "calcutta": "Kolkata",
    "madras": "Chennai",
    "poona": "Pune",
    "baroda": "Vadodara",
    "baroda city": "Vadodara",
    "ahmedabad": "Ahmedabad",   # canonical — keep for legacy spellings
    "trivandrum": "Thiruvananthapuram",
    "cochin": "Ernakulam",      # Kochi is in Ernakulam district
    "kochi": "Ernakulam",
    "calicut": "Kozhikode",
    "kozhikode": "Kozhikode",   # explicit (some sources use both)
    "simla": "Shimla",
    "mussoorie": "Dehradun",    # common misattribution
    "darjeeling": "Darjeeling",
    "shillong": "East Khasi Hills",  # Shillong is capital of Meghalaya, in East Khasi Hills dist
    # ---- State renames that appear in older district names ----
    "orissa": "Odisha",         # state-level; used when state name appears in district context
    "pondicherry": "Puducherry",
    "uttaranchal": "Uttarakhand",
    # ---- District-level renames ----
    "allahabad": "Prayagraj",
    "gurgaon": "Gurugram",
    "gurugram": "Gurugram",     # canonical; include for robustness
    "jubbulpore": "Jabalpur",
    "mughalsarai": "Chandauli", # Mughalsarai merged into Chandauli dist
    "faizabad": "Ayodhya",
    "muzaffarnagar": "Muzaffarnagar",
    "gorakhpur": "Gorakhpur",
    "agra": "Agra",
    "aligarh": "Aligarh",
    "meerut": "Meerut",
    "kanpur": "Kanpur Nagar",
    "kanpur city": "Kanpur Nagar",
    "varanasi": "Varanasi",
    "banaras": "Varanasi",
    "benares": "Varanasi",
    "lucknow": "Lucknow",
    # ---- Bihar splits / new districts ----
    "sheohar": "Sheohar",
    "araria": "Araria",
    "arwal": "Arwal",
    # ---- Jharkhand (carved from Bihar 2000) ----
    "dhanbad": "Dhanbad",
    "jamshedpur": "East Singhbhum",  # Jamshedpur city is in East Singhbhum
    "jamshedpur district": "East Singhbhum",
    # ---- Chhattisgarh (carved from MP 2000) ----
    "raipur": "Raipur",
    "bilaspur": "Bilaspur",
    "durg": "Durg",
    # ---- Uttarakhand districts ----
    "dehradun": "Dehradun",
    "haridwar": "Haridwar",
    "hardwar": "Haridwar",
    "nainital": "Nainital",
    "almora": "Almora",
    # ---- Telangana districts (post-2014 state creation) ----
    "hyderabad": "Hyderabad",
    "secunderabad": "Hyderabad",
    "rangareddy": "Ranga Reddy",
    "ranga reddy": "Ranga Reddy",
    "medak": "Medak",
    "mahbubnagar": "Mahbubnagar",
    "nizamabad": "Nizamabad",
    "karimnagar": "Karimnagar",
    "warangal": "Warangal Urban",
    "warangal urban": "Warangal Urban",
    "warangal rural": "Warangal Rural",
    "khammam": "Khammam",
    "nalgonda": "Nalgonda",
    "adilabad": "Adilabad",
    # ---- Andhra Pradesh ----
    "vishakhapatnam": "Visakhapatnam",
    "vizag": "Visakhapatnam",
    "visakhapatnam": "Visakhapatnam",
    "vijayawada": "NTR",          # Vijayawada is in NTR district (post-2022)
    "guntur": "Guntur",
    "kurnool": "Kurnool",
    "krishna": "NTR",             # Krishna district was renamed/split into NTR and other dists 2022
    "nellore": "Sri Potti Sriramulu Nellore",
    "east godavari": "Kakinada",  # post-2022 Andhra reorganisation
    "west godavari": "Eluru",     # post-2022 Andhra reorganisation
    # ---- Maharashtra ----
    "aurangabad": "Chhatrapati Sambhajinagar",  # renamed 2023
    "osmanabad": "Dharashiv",                   # renamed 2023
    "nasik": "Nashik",
    "ratnagiri": "Ratnagiri",
    "solapur": "Solapur",
    "nagpur": "Nagpur",
    "amravati": "Amravati",
    "akola": "Akola",
    "parbhani": "Parbhani",
    "kolhapur": "Kolhapur",
    "satara": "Satara",
    "sangli": "Sangli",
    # ---- Karnataka ----
    "mysore": "Mysuru",
    "mysuru": "Mysuru",
    "mangalore": "Dakshina Kannada",
    "hubli": "Dharwad",           # Hubli-Dharwad is one district
    "hubli dharwad": "Dharwad",
    "bellary": "Vijayanagara",    # Bellary split into Bellary + Vijayanagara 2021
    # ---- Tamil Nadu ----
    "madurai": "Madurai",
    "coimbatore": "Coimbatore",
    "tirunelveli": "Tirunelveli",
    "tiruchy": "Tiruchirappalli",
    "trichy": "Tiruchirappalli",
    "tiruchirappalli": "Tiruchirappalli",
    "salem": "Salem",
    "erode": "Erode",
    # ---- Kerala ----
    "trichur": "Thrissur",
    "thrissur": "Thrissur",
    "malappuram": "Malappuram",
    "palakkad": "Palakkad",
    "palghat": "Palakkad",
    "kannur": "Kannur",
    "cannanore": "Kannur",
    "kasaragod": "Kasaragod",
    "alappuzha": "Alappuzha",
    "alleppey": "Alappuzha",
    "kollam": "Kollam",
    "quilon": "Kollam",
    "pathanamthitta": "Pathanamthitta",
    "idukki": "Idukki",
    # ---- West Bengal ----
    "howrah": "Howrah",
    "hooghly": "Hooghly",
    "burdwan": "Paschim Bardhaman",  # Burdwan split 2017 into Purba + Paschim Bardhaman
    "bardhaman": "Paschim Bardhaman",
    "purba bardhaman": "Purba Bardhaman",
    "midnapore": "Paschim Medinipur",  # West Midnapore
    "west midnapore": "Paschim Medinipur",
    "east midnapore": "Purba Medinipur",
    "murshidabad": "Murshidabad",
    "malda": "Malda",
    "nadia": "Nadia",
    "north 24 parganas": "North Twenty Four Parganas",
    "south 24 parganas": "South Twenty Four Parganas",
    "24 parganas north": "North Twenty Four Parganas",
    "24 parganas south": "South Twenty Four Parganas",
    # ---- Assam & NE ----
    "kamrup metro": "Kamrup Metropolitan",
    "kamrup metropolitan": "Kamrup Metropolitan",
    "guwahati": "Kamrup Metropolitan",
    # ---- Jammu & Kashmir / Ladakh (post-2019 UT reorganisation) ----
    "jammu": "Jammu",
    "srinagar": "Srinagar",
    "kashmir": "Srinagar",         # often used loosely
    "leh": "Leh",
    "kargil": "Kargil",
    # ---- Himachal Pradesh ----
    "kangra": "Kangra",
    "kullu": "Kullu",
    # ---- Punjab / Haryana ----
    "ambala": "Ambala",
    "karnal": "Karnal",
    "rohtak": "Rohtak",
    "faridabad": "Faridabad",
    "ludhiana": "Ludhiana",
    "amritsar": "Amritsar",
    "jalandhar": "Jalandhar",
    "patiala": "Patiala",
    # ---- Rajasthan ----
    "jaipur": "Jaipur",
    "jodhpur": "Jodhpur",
    "udaipur": "Udaipur",
    "bikaner": "Bikaner",
    "kota": "Kota",
    "ajmer": "Ajmer",
    "bharatpur": "Bharatpur",
    # ---- Gujarat ----
    "surat": "Surat",
    "rajkot": "Rajkot",
    "bhavnagar": "Bhavnagar",
    "jamnagar": "Jamnagar",
    "gandhinagar": "Gandhinagar",
    "mehsana": "Mahesana",
    # ---- Madhya Pradesh ----
    "bhopal": "Bhopal",
    "indore": "Indore",
    "gwalior": "Gwalior",
    "jabalpur": "Jabalpur",
    "jabalpur division": "Jabalpur",
    "rewa": "Rewa",
    "sagar": "Sagar",
    "ujjain": "Ujjain",
    # ---- Odisha ----
    "puri": "Puri",
    "bhubaneswar": "Khurda",    # Bhubaneswar is in Khurda district
    "cuttack": "Cuttack",
    "sambalpur": "Sambalpur",
    "koraput": "Koraput",
    "sundargarh": "Sundergarh",
    # ---- Delhi ----
    "delhi": "New Delhi",
    "new delhi": "New Delhi",
    "north delhi": "North Delhi",
    "south delhi": "South Delhi",
    "east delhi": "East Delhi",
    "west delhi": "West Delhi",
    "central delhi": "Central Delhi",
    "north west delhi": "North West Delhi",
    "south west delhi": "South West Delhi",
    "north east delhi": "North East Delhi",
    "shahdara": "Shahdara",
}

# ---------------------------------------------------------------------------
# District history: major boundary change events since 2001
# (starter set — extend as more events are researched)
# format: list of dicts with keys matching district_history table columns
#
# NOTE: If the district_history table doesn't exist yet (migration not yet
# applied), the script will skip this section and print a warning.
# ---------------------------------------------------------------------------
_DISTRICT_HISTORY: list[dict] = [
    # ---- New states carved from existing states (2000) ----
    # Jharkhand from Bihar
    {"event_type": "state_creation", "year": 2000, "description":
     "Jharkhand state created from southern Bihar; 18 districts transferred"},
    # Chhattisgarh from Madhya Pradesh
    {"event_type": "state_creation", "year": 2000, "description":
     "Chhattisgarh state created from eastern MP; 16 districts transferred"},
    # Uttarakhand from Uttar Pradesh
    {"event_type": "state_creation", "year": 2000, "description":
     "Uttarakhand (Uttaranchal) state created from hill districts of UP; 13 districts transferred"},

    # ---- Telangana ----
    {"event_type": "state_creation", "year": 2014, "description":
     "Telangana state created from Andhra Pradesh; 10 initial districts"},
    {"event_type": "reorganisation", "year": 2016, "description":
     "Telangana reorganised from 10 to 31 districts; major splits across all original districts"},
    {"event_type": "reorganisation", "year": 2019, "description":
     "Telangana further reorganised to 33 districts"},
    {"event_type": "reorganisation", "year": 2022, "description":
     "Telangana reorganised to 33 renamed/restructured districts"},

    # ---- Andhra Pradesh ----
    {"event_type": "reorganisation", "year": 2022, "description":
     "Andhra Pradesh reorganised from 13 to 26 districts; all existing districts were split"},

    # ---- Rajasthan ----
    {"event_type": "creation", "year": 2023, "description":
     "Rajasthan created 17 new districts and 3 new divisions; total districts increased from 33 to 50"},

    # ---- Jammu & Kashmir / Ladakh ----
    {"event_type": "ut_creation", "year": 2019, "description":
     "J&K state bifurcated into two UTs: Jammu & Kashmir (with legislature) and Ladakh (without)"},
    {"event_type": "creation", "year": 2019, "description":
     "Ladakh UT created with 2 districts: Leh and Kargil"},

    # ---- Karnataka ----
    {"event_type": "creation", "year": 2021, "description":
     "Vijayanagara district created by bifurcating Bellary district, Karnataka"},

    # ---- Maharashtra ----
    {"event_type": "rename", "year": 2023, "description":
     "Aurangabad district renamed to Chhatrapati Sambhajinagar"},
    {"event_type": "rename", "year": 2023, "description":
     "Osmanabad district renamed to Dharashiv"},

    # ---- Uttar Pradesh ----
    {"event_type": "rename", "year": 2018, "description":
     "Allahabad district renamed to Prayagraj"},
    {"event_type": "rename", "year": 2018, "description":
     "Faizabad district renamed to Ayodhya"},
    {"event_type": "creation", "year": 2017, "description":
     "Sambhal district created by bifurcating Moradabad district, UP"},
    {"event_type": "creation", "year": 2012, "description":
     "Amethi district created from Sultanpur district, UP"},
    {"event_type": "creation", "year": 2010, "description":
     "Hapur district created from Ghaziabad district, UP"},
    {"event_type": "creation", "year": 2011, "description":
     "Shamli district created from Muzaffarnagar district, UP"},

    # ---- Assam ----
    {"event_type": "creation", "year": 2015, "description":
     "Kamrup Metropolitan and Kamrup (Rural) formally separated in records"},
    {"event_type": "creation", "year": 2015, "description":
     "West Karbi Anglong district created by bifurcating Karbi Anglong, Assam"},
    {"event_type": "creation", "year": 2016, "description":
     "Majuli district created from Jorhat district, Assam — world's largest river island"},

    # ---- West Bengal ----
    {"event_type": "creation", "year": 2017, "description":
     "Burdwan (Bardhaman) district bifurcated into Purba Bardhaman and Paschim Bardhaman, West Bengal"},
    {"event_type": "creation", "year": 2022, "description":
     "Jhargram district formally separated from West Midnapore (Paschim Medinipur), West Bengal"},
    {"event_type": "creation", "year": 2022, "description":
     "Alipurduar district created from Jalpaiguri district, West Bengal"},
    {"event_type": "creation", "year": 2014, "description":
     "Kalimpong district created from Darjeeling district, West Bengal"},

    # ---- Bihar ----
    {"event_type": "creation", "year": 2001, "description":
     "Arwal district created from Jehanabad district, Bihar"},
    {"event_type": "creation", "year": 2001, "description":
     "Jamui, Lakhisarai, Sheikhpura created from Munger district, Bihar"},
    {"event_type": "creation", "year": 2001, "description":
     "Supaul district created from Saharsa district, Bihar"},

    # ---- Chhattisgarh ----
    {"event_type": "creation", "year": 2012, "description":
     "Chhattisgarh created 9 new districts; total increased from 18 to 27"},
    {"event_type": "creation", "year": 2022, "description":
     "Chhattisgarh created 4 new districts from existing ones; total increased to 33"},

    # ---- Madhya Pradesh ----
    {"event_type": "creation", "year": 2003, "description":
     "Anuppur district created from Shahdol district, MP"},
    {"event_type": "creation", "year": 2003, "description":
     "Ashoknagar district created from Guna district, MP"},
    {"event_type": "creation", "year": 2003, "description":
     "Burhanpur district created from Khandwa district, MP"},

    # ---- Tamil Nadu ----
    {"event_type": "creation", "year": 2022, "description":
     "Tamil Nadu created 38 new districts from existing ones; total increased from 32 to 38"},

    # ---- Himachal Pradesh ----
    {"event_type": "creation", "year": 2011, "description":
     "Lahaul and Spiti district boundaries unchanged; Sirmaur administrative adjustments"},

    # ---- Haryana ----
    {"event_type": "creation", "year": 2016, "description":
     "Charkhi Dadri district created from Bhiwani district, Haryana"},

    # ---- Gujarat ----
    {"event_type": "creation", "year": 2013, "description":
     "Botad district created from Bhavnagar and Ahmedabad districts, Gujarat"},
    {"event_type": "creation", "year": 2013, "description":
     "Morbi district created from Rajkot district, Gujarat"},
    {"event_type": "creation", "year": 2013, "description":
     "Devbhumi Dwarka district created from Jamnagar district, Gujarat"},
    {"event_type": "creation", "year": 2013, "description":
     "Gir Somnath district created from Junagadh district, Gujarat"},
    {"event_type": "creation", "year": 2013, "description":
     "Aravalli district created from Sabarkantha district, Gujarat"},
    {"event_type": "creation", "year": 2013, "description":
     "Mahisagar district created from Panchmahal/Vadodara districts, Gujarat"},
    {"event_type": "creation", "year": 2013, "description":
     "Chhota Udaipur district created from Vadodara district, Gujarat"},
    {"event_type": "creation", "year": 2018, "description":
     "Dang district boundaries adjusted — Ahwa remains district HQ"},

    # ---- Odisha ----
    {"event_type": "creation", "year": 2011, "description":
     "Nabarangapur district created from Koraput district, Odisha"},

    # ---- Delhi ----
    {"event_type": "reorganisation", "year": 2012, "description":
     "Delhi reorganised from 9 to 11 districts with Shahdara and South East Delhi created"},
]


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _lookup_lgd_code(cur, canonical_name: str) -> int | None:
    """Case-insensitive lookup of lgd_code from lgd_districts."""
    cur.execute(
        "SELECT lgd_code FROM lgd_districts WHERE LOWER(district_name) = LOWER(%s) LIMIT 1",
        (canonical_name,),
    )
    row = cur.fetchone()
    return row[0] if row else None


def _seed_manual_aliases(conn) -> tuple[int, list[str]]:
    """Insert hardcoded aliases.  Returns (inserted, unresolved_canonicals)."""
    inserted = 0
    unresolved: list[str] = []

    with conn.cursor() as cur:
        for alias, canonical in _MANUAL_ALIASES.items():
            lgd_code = _lookup_lgd_code(cur, canonical)
            if lgd_code is None:
                unresolved.append(f"{alias} → {canonical}")
                continue
            cur.execute(
                """
                INSERT INTO district_aliases (alias, lgd_code, source)
                VALUES (%s, %s, 'manual')
                ON CONFLICT (alias) DO NOTHING
                """,
                (alias, lgd_code),
            )
            if cur.rowcount > 0:
                inserted += 1

    conn.commit()
    return inserted, unresolved


def _seed_suffix_variants(conn) -> int:
    """Generate and insert common suffix/prefix variants for all canonical names.

    Examples:
    - "Bangalore District" → Bengaluru
    - "North West Delhi District" → North West Delhi
    - "Shimla Zila" → Shimla
    """
    _STRIP_SUFFIXES = [" district", " zila", " jilla", " dist.", " dt.", " dist"]
    _STRIP_PREFIXES = []  # currently no prefix stripping

    inserted = 0

    with conn.cursor() as cur:
        cur.execute("SELECT lgd_code, district_name FROM lgd_districts")
        districts = cur.fetchall()

        for lgd_code, name in districts:
            candidates = set()
            lower = name.strip().lower()

            # suffix stripping
            for suffix in _STRIP_SUFFIXES:
                if lower.endswith(suffix):
                    candidates.add(lower[: -len(suffix)].strip())
                # also generate the WITH-suffix variant
                candidates.add(lower + suffix)

            for candidate in candidates:
                if not candidate or candidate == lower:
                    continue  # skip empty or identical to canonical
                cur.execute(
                    """
                    INSERT INTO district_aliases (alias, lgd_code, source)
                    VALUES (%s, %s, 'auto')
                    ON CONFLICT (alias) DO NOTHING
                    """,
                    (candidate, lgd_code),
                )
                if cur.rowcount > 0:
                    inserted += 1

    conn.commit()
    return inserted


def _seed_district_history(conn) -> tuple[int, bool]:
    """Insert district history events.

    Returns (rows_inserted, table_exists).
    If the table doesn't exist, returns (0, False).
    """
    # Check if table exists
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public'
                AND table_name = 'district_history'
            )
            """
        )
        if not cur.fetchone()[0]:
            return 0, False

    inserted = 0
    with conn.cursor() as cur:
        for event in _DISTRICT_HISTORY:
            cur.execute(
                """
                INSERT INTO district_history (event_type, year, description)
                VALUES (%s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (event["event_type"], event["year"], event["description"]),
            )
            if cur.rowcount > 0:
                inserted += 1

    conn.commit()
    return inserted, True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    print("Connecting to PostgreSQL …")
    conn = get_connection()

    try:
        # 1. Hardcoded manual aliases
        print("\n--- Seeding manual aliases ---")
        manual_inserted, unresolved = _seed_manual_aliases(conn)
        print(f"  Inserted: {manual_inserted} manual aliases")
        if unresolved:
            print(f"  Could not resolve {len(unresolved)} target names in lgd_districts:")
            for item in unresolved[:20]:
                print(f"    {item}")
            if len(unresolved) > 20:
                print(f"    … and {len(unresolved) - 20} more")

        # 2. Auto-generated suffix/prefix variants
        print("\n--- Seeding suffix/prefix auto-variants ---")
        auto_inserted = _seed_suffix_variants(conn)
        print(f"  Inserted: {auto_inserted} auto-variant aliases")

        # 3. District history
        print("\n--- Seeding district history ---")
        hist_inserted, hist_exists = _seed_district_history(conn)
        if hist_exists:
            print(f"  Inserted: {hist_inserted} district history events")
        else:
            print(
                "  district_history table not found — skipping.  "
                "Apply the relevant migration and re-run to populate history."
            )

        # Summary counts
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM district_aliases WHERE source = 'manual'"
            )
            total_manual = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM district_aliases")
            total_aliases = cur.fetchone()[0]

        print(f"\nFinal counts:")
        print(f"  district_aliases total:    {total_aliases}")
        print(f"  district_aliases (manual): {total_manual}")

        if total_manual < 50:
            print(
                f"WARNING: Only {total_manual} manual aliases in DB "
                "(expected >= 50).  Some canonical names may not have "
                "matched lgd_districts — check the unresolved list above."
            )
        else:
            print("Manual alias seeding complete.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
