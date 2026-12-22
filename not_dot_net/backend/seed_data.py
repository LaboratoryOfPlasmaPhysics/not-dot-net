"""Seed data for development — ~100 people and ~20 workflows."""

import random
from datetime import date, timedelta

TEAMS = [
    "Plasma Physics",
    "Instrumentation",
    "Space Weather",
    "Theory & Simulation",
    "Administration",
]

OFFICES = [f"{bldg}{floor}{room:02d}" for bldg in "ABC" for floor in "123" for room in range(1, 12)]

TITLES_BY_STATUS = {
    "researcher": ["Research Scientist", "Research Director", "Senior Researcher", "Associate Researcher"],
    "engineer": ["Senior Engineer", "Research Engineer", "Software Engineer", "Electronics Engineer"],
    "phd_student": ["PhD Student"],
    "postdoc": ["Postdoc"],
    "intern": ["Intern"],
    "visitor": ["Visiting Researcher", "Visiting Professor"],
    "admin_staff": ["Administrative Assistant", "HR Officer", "IT Support", "Lab Manager", "Secretary"],
}

FIRST_NAMES = [
    "Marie", "Pierre", "Sophie", "Lucas", "Emma", "Thomas", "Camille", "Jean",
    "Alice", "Nicolas", "Léa", "Hugo", "Chloé", "Maxime", "Julie", "Antoine",
    "Clara", "Alexandre", "Inès", "Raphaël", "Manon", "Louis", "Sarah", "Gabriel",
    "Laura", "Théo", "Margaux", "Adrien", "Pauline", "Victor", "Anaïs", "Quentin",
    "Charlotte", "Julien", "Océane", "Romain", "Mathilde", "Clément", "Émilie", "Florian",
    "Aurélie", "Bastien", "Marine", "Damien", "Céline", "Thibault", "Mélanie", "Xavier",
    "Nathalie", "Yann", "Sandrine", "Olivier", "Isabelle", "François", "Véronique",
    "Éric", "Laurence", "Stéphane", "Catherine", "Frédéric", "Hélène", "Arnaud",
]

LAST_NAMES = [
    "Dumont", "Martin", "Bernard", "Petit", "Leroy", "Moreau", "Dupont", "Roux",
    "Lambert", "Bonnet", "Girard", "Morel", "Simon", "Laurent", "Michel", "Garcia",
    "Thomas", "Robert", "Richard", "Lefebvre", "David", "Mercier", "Bertrand", "Fournier",
    "Dubois", "Blanc", "Guérin", "Perrin", "Robin", "Faure", "Fontaine", "Chevalier",
    "Renard", "Picard", "Gauthier", "Barbier", "Marchand", "Lemaire", "Masson", "Collet",
    "Muller", "Deschamps", "Brun", "Leclerc", "Vidal", "Boucher", "Charpentier", "Rey",
]


def _generate_people(n: int = 100, rng: random.Random | None = None) -> list[dict]:
    """Generate n fake people with realistic LPP-style data."""
    rng = rng or random.Random(42)  # deterministic for reproducible dev data

    # Role distribution: ~60% staff, ~15% member (phd/intern), ~15% director, ~10% admin_staff
    statuses_weights = [
        ("researcher", "staff", 35),
        ("engineer", "staff", 15),
        ("phd_student", "member", 10),
        ("postdoc", "staff", 10),
        ("intern", "member", 5),
        ("visitor", "member", 5),
        ("admin_staff", "staff", 10),
        ("researcher", "director", 10),
    ]
    statuses = []
    roles = []
    for status, role, weight in statuses_weights:
        statuses.extend([status] * weight)
        roles.extend([role] * weight)

    used_emails = set()
    people = []

    for i in range(n):
        first = rng.choice(FIRST_NAMES)
        last = rng.choice(LAST_NAMES)

        # Ensure unique emails
        base_email = f"{first.lower().replace('é','e').replace('è','e').replace('ë','e').replace('ê','e').replace('à','a').replace('â','a').replace('î','i').replace('ï','i').replace('ô','o').replace('û','u').replace('ù','u').replace('ç','c')}.{last.lower().replace('é','e').replace('è','e').replace('ê','e').replace('ë','e').replace('à','a').replace('â','a').replace('î','i').replace('ï','i').replace('ô','o').replace('û','u').replace('ù','u').replace('ç','c')}@lpp.polytechnique.fr"
        email = base_email
        suffix = 2
        while email in used_emails:
            email = base_email.replace("@", f"{suffix}@")
            suffix += 1
        used_emails.add(email)

        idx = rng.randint(0, len(statuses) - 1)
        status = statuses[idx]
        role = roles[idx]
        title = rng.choice(TITLES_BY_STATUS[status])

        # Permanent statuses get only start_date; fixed-term get both
        permanent = status in ("researcher", "engineer", "admin_staff")
        ref = date(2026, 3, 22)
        start = ref - timedelta(days=rng.randint(30, 3650))
        end = None
        if not permanent:
            duration = {
                "phd_student": rng.randint(365 * 2, 365 * 4),
                "postdoc": rng.randint(365, 365 * 3),
                "intern": rng.randint(30, 180),
                "visitor": rng.randint(14, 365),
            }
            end = start + timedelta(days=duration.get(status, 365))

        people.append({
            "email": email,
            "full_name": f"{first} {last}",
            "team": rng.choice(TEAMS),
            "office": rng.choice(OFFICES),
            "phone": f"+33 1 69 33 {4000 + i:04d}",
            "title": title,
            "employment_status": status,
            "start_date": start.isoformat(),
            "end_date": end.isoformat() if end else None,
            "role": role,
        })

    return people


_FAKE_USERS_CACHE: list[dict] | None = None


def get_fake_users() -> list[dict]:
    """Lazily generate fake users (only on first call, not at import time)."""
    global _FAKE_USERS_CACHE
    if _FAKE_USERS_CACHE is None:
        _FAKE_USERS_CACHE = _generate_people(100)
    return _FAKE_USERS_CACHE


# --- Workflow seed data ---

WORKFLOW_SEEDS = [
    # VPN access requests in various states
    {"type": "vpn_access", "step": "request", "action": None, "data": {"target_name": "Carlos Rivera", "target_email": "carlos.rivera@external.org", "justification": "Needs remote access to simulation cluster"}},
    {"type": "vpn_access", "step": "approval", "action": "submit", "data": {"target_name": "Yuki Tanaka", "target_email": "yuki.tanaka@external.org", "justification": "Collaborator on MMS project"}},
    {"type": "vpn_access", "step": "done", "action": "approve", "data": {"target_name": "Anna Müller", "target_email": "anna.mueller@tu-berlin.de", "justification": "Joint plasma simulation campaign"}},
    {"type": "vpn_access", "step": "rejected", "action": "reject", "data": {"target_name": "Bob Smith", "target_email": "bob@example.com", "justification": "Temporary access"}, "comment": "Insufficient justification"},
    {"type": "vpn_access", "step": "approval", "action": "submit", "data": {"target_name": "Mei Lin", "target_email": "mei.lin@pku.edu.cn", "justification": "Data analysis for BepiColombo"}},
    {"type": "vpn_access", "step": "request", "action": None, "data": {"target_name": "Dmitry Volkov", "target_email": "d.volkov@iki.rssi.ru"}},
    # Onboarding requests in various states
    {"type": "onboarding", "step": "request", "action": None, "data": {"contact_email": "lena.fischer@tu-berlin.de", "status": "PostDoc", "employer": "CNRS", "start_date": "2026-04-15"}},
    {"type": "onboarding", "step": "newcomer_info", "action": "submit", "data": {"contact_email": "james.chen@caltech.edu", "status": "Visiting Researcher", "employer": "Other", "start_date": "2026-04-01", "first_name": "James", "last_name": "Chen"}},
    {"type": "onboarding", "step": "admin_validation", "action": "submit", "data": {"contact_email": "aisha.patel@imperial.ac.uk", "status": "PhD", "employer": "Polytechnique", "start_date": "2026-05-01", "first_name": "Aisha", "last_name": "Patel", "phone": "+44 20 7946 0958", "emergency_contact": "+44 20 7946 0123"}},
    {"type": "onboarding", "step": "done", "action": "approve", "data": {"contact_email": "marco.rossi@inaf.it", "status": "Visiting Researcher", "employer": "CNRS", "start_date": "2026-03-01", "first_name": "Marco", "last_name": "Rossi", "phone": "+1 415 555 0101", "emergency_contact": "+1 415 555 0102"}},
    {"type": "onboarding", "step": "rejected", "action": "reject", "data": {"contact_email": "test@test.com", "status": "Intern", "employer": "Polytechnique", "start_date": "2026-06-01", "first_name": "Test", "last_name": "Person"}, "comment": "Position cancelled"},
    {"type": "onboarding", "step": "newcomer_info", "action": "submit", "data": {"contact_email": "sakura.yamamoto@isas.jaxa.jp", "status": "Visiting Researcher", "employer": "Other", "start_date": "2026-04-10", "first_name": "Sakura", "last_name": "Yamamoto"}},
    {"type": "onboarding", "step": "request", "action": None, "data": {"contact_email": "henrik@kth.se", "status": "PhD", "employer": "Sorbonne Université", "start_date": "2026-09-01"}},
    {"type": "onboarding", "step": "admin_validation", "action": "submit", "data": {"contact_email": "fatima.alsaid@kaust.edu.sa", "status": "PostDoc", "employer": "CNRS", "start_date": "2026-05-15", "first_name": "Fatima", "last_name": "Al-Said", "phone": "+1 415 555 0103", "emergency_contact": "+1 415 555 0104"}},
    # More VPN in different states
    {"type": "vpn_access", "step": "done", "action": "approve", "data": {"target_name": "Elena Popov", "target_email": "elena.popov@msu.ru", "justification": "Solar wind data analysis collaboration"}},
    {"type": "vpn_access", "step": "approval", "action": "submit", "data": {"target_name": "Pedro Santos", "target_email": "pedro.santos@esa.int", "justification": "ESA project partner — JUICE mission"}},
    {"type": "vpn_access", "step": "request", "action": None, "data": {"target_name": "Ingrid Olsen", "target_email": "ingrid.olsen@uio.no", "justification": "Aurora modeling project"}},
    {"type": "onboarding", "step": "done", "action": "approve", "data": {"contact_email": "wei.zhang@cas.cn", "status": "Visiting Researcher", "employer": "Other", "start_date": "2026-02-15", "first_name": "Wei", "last_name": "Zhang", "phone": "+1 415 555 0105", "emergency_contact": "+1 415 555 0106"}},
    {"type": "onboarding", "step": "newcomer_info", "action": "submit", "data": {"contact_email": "priya.sharma@iisc.ac.in", "status": "PhD", "employer": "CNRS", "start_date": "2026-06-15", "first_name": "Priya", "last_name": "Sharma"}},
    {"type": "vpn_access", "step": "rejected", "action": "reject", "data": {"target_name": "Unknown User", "target_email": "unknown@unknown.com"}, "comment": "Cannot verify identity"},
]


SEED_RESOURCES = [
    {"name": "Salle Calcul PC-01", "type": "desktop", "location": "Palaiseau",
     "specs": {"cpu": "AMD EPYC 7543 (32c/64t)", "ram": "128 GB", "hdd": "2 TB NVMe", "gpu": "—"}},
    {"name": "Salle Calcul PC-02", "type": "desktop", "location": "Palaiseau",
     "specs": {"cpu": "AMD EPYC 7543 (32c/64t)", "ram": "128 GB", "hdd": "2 TB NVMe", "gpu": "—"}},
    {"name": "Salle Calcul PC-03", "type": "desktop", "location": "Palaiseau",
     "specs": {"cpu": "Intel Xeon W-2255 (16c/32t)", "ram": "64 GB", "hdd": "1 TB NVMe", "gpu": "—"}},
    {"name": "Portable Dell-01", "type": "laptop", "location": "Palaiseau",
     "specs": {"cpu": "Intel i7-1365U", "ram": "16 GB", "hdd": "512 GB SSD", "gpu": "Integrated"}},
    {"name": "Portable Dell-02", "type": "laptop", "location": "Jussieu",
     "specs": {"cpu": "Intel i7-1365U", "ram": "16 GB", "hdd": "512 GB SSD", "gpu": "Integrated"}},
    {"name": "Portable Mac-01", "type": "laptop", "location": "Jussieu",
     "specs": {"cpu": "Apple M3 Pro (12c)", "ram": "36 GB", "hdd": "512 GB SSD", "gpu": "M3 Pro (18c GPU)"}},
    {"name": "GPU Workstation", "type": "desktop", "location": "Palaiseau",
     "specs": {"cpu": "AMD EPYC 7543 (32c/64t)", "ram": "256 GB", "hdd": "4 TB NVMe", "gpu": "NVIDIA A100 80GB"}},
    {"name": "Salle Manip PC", "type": "desktop", "location": "Jussieu",
     "specs": {"cpu": "Intel i5-12400", "ram": "16 GB", "hdd": "256 GB SSD", "gpu": "—"},
     "description": "Connected to plasma chamber instruments"},
]
