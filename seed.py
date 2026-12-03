from main import SessionLocal, User, hash_password

USERS = [
    ("Admin", "admin@crm.com", "Admin@123", "admin"),
    ("RM One", "rm1@crm.com", "Rm1@12345", "rm"),
    ("RM Two", "rm2@crm.com", "Rm2@12345", "rm"),
    ("RM Three", "rm3@crm.com", "Rm3@12345", "rm"),
]

db = SessionLocal()
for name, email, password, role in USERS:
    if not db.query(User).filter(User.email == email).first():
        db.add(User(name=name, email=email,
                    password_hash=hash_password(password), role=role))
db.commit()
db.close()
print("Users ready")
