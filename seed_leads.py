import random
from collections import Counter
from datetime import datetime, timedelta
from main import SessionLocal, User, Lead

random.seed(42)            # same data every run
NOW = datetime.utcnow()

NAMES = [
    "Rahul Mehta", "Priya Shah", "Amit Patel", "Neha Desai", "Vikram Joshi",
    "Sneha Kulkarni", "Rohan Gupta", "Anjali Verma", "Karan Malhotra", "Pooja Nair",
    "Suresh Iyer", "Divya Reddy", "Manish Agarwal", "Kavita Rao", "Nikhil Bansal",
    "Ritu Sharma", "Arjun Singh", "Meera Pillai", "Sanjay Thakkar", "Hetal Modi",
    "Deepak Chauhan", "Swati Jain", "Harsh Trivedi", "Nidhi Bhatt", "Yash Parikh",
    "Komal Solanki", "Mitesh Vyas", "Foram Dave", "Jignesh Rathod", "Bhavna Pandya",
    "Tushar Kapoor", "Shreya Menon", "Aditya Kumar", "Isha Banerjee", "Gaurav Saxena",
    "Pallavi Deshmukh",
]
DOMAINS = ["gmail.com", "yahoo.com", "outlook.com"]

SOURCES = [
    ("Meta Ads", "SIP Awareness Q4"),
    ("Meta Ads", "Diwali Investment Offer"),
    ("Google Ads", "Mutual Fund Search"),
    ("Google Ads", "Wealth Management Search"),
    ("Website", "Contact Us Form"),
    ("Landing Page", "PMS Webinar"),
    ("Social Media", "LinkedIn Outreach"),
    ("Social Media", "Instagram Reels"),
    ("Manual", "Admin Entry"),
]
LOST_REASONS = ["Not Interested", "No Response", "Investment Deferred",
                "Competitor Selected", "Not Eligible", "Other"]
DEAL_VALUES = [50000, 100000, 150000, 250000, 500000, 750000, 1000000]

# 12 leads per RM, with a spread of stages
STATUS_PLAN = [
    "Assigned", "Assigned", "Contact Attempted", "Contacted", "Contacted",
    "Interested", "Interested", "Follow-up Required",
    "Negotiation/Documentation", "Converted", "Converted", "Lost",
]
CONTACTED_STATUSES = {"Contacted", "Interested", "Follow-up Required",
                      "Negotiation/Documentation", "Converted"}
FOLLOWUP_STATUSES = {"Contact Attempted", "Contacted", "Interested",
                     "Follow-up Required", "Negotiation/Documentation"}


def day_at(offset_days, hour):
    d = NOW + timedelta(days=offset_days)
    return d.replace(hour=hour, minute=0, second=0, microsecond=0)


db = SessionLocal()

if db.query(Lead).count() > 0:
    print("Leads already exist. Nothing done.")
    raise SystemExit

rms = db.query(User).filter(User.role == "rm").order_by(User.id).all()
if len(rms) != 3:
    raise SystemExit("Run seed.py first (needs 3 RMs).")

used_mobiles = set()
rows = []
n = 0

for rm in rms:
    statuses = STATUS_PLAN[:]
    random.shuffle(statuses)
    for status in statuses:
        name = NAMES[n]
        n += 1

        mobile = random.choice("6789") + "".join(random.choices("0123456789", k=9))
        while mobile in used_mobiles:
            mobile = random.choice("6789") + "".join(random.choices("0123456789", k=9))
        used_mobiles.add(mobile)

        email = name.lower().replace(" ", ".") + "@" + random.choice(DOMAINS)
        source, campaign = random.choice(SOURCES)

        if status == "Converted":
            age = random.randint(20, 60)
        elif status == "Lost":
            age = random.randint(10, 60)
        else:
            age = random.randint(3, 45)
        created = NOW - timedelta(days=age, hours=random.randint(0, 8),
                                  minutes=random.randint(0, 59))

        lost_reason = random.choice(LOST_REASONS) if status == "Lost" else None
        deal_value = random.choice(DEAL_VALUES) if status == "Converted" else None
        converted_at = (created + timedelta(days=random.randint(7, 18))
                        if status == "Converted" else None)

        contacted_at = None
        if status in CONTACTED_STATUSES or (status == "Lost" and lost_reason != "No Response"):
            delay = timedelta(minutes=random.choice([10, 25, 45, 90, 240, 1440, 2880]))
            contacted_at = min(created + delay, NOW)

        next_followup = None
        if status in FOLLOWUP_STATUSES:
            next_followup = day_at(random.choice([-3, -1, 0, 0, 1, 2, 5]),
                                   random.choice([10, 12, 15, 17]))

        rows.append(dict(
            name=name, mobile=mobile, email=email, source=source, campaign=campaign,
            status=status, owner_id=rm.id, deal_value=deal_value,
            lost_reason=lost_reason, next_followup=next_followup,
            contacted_at=contacted_at, converted_at=converted_at, created_at=created,
        ))

# Oldest lead gets LD-0001
rows.sort(key=lambda r: r["created_at"])
for i, r in enumerate(rows, 1):
    db.add(Lead(lead_code=f"LD-{i:04d}", **r))
db.commit()

print("Total leads:", len(rows))
print("Per RM    :", dict(Counter(r["owner_id"] for r in rows)))
print("Per status:", dict(Counter(r["status"] for r in rows)))
print("Per source:", dict(Counter(r["source"] for r in rows)))
db.close()
