"""Writes knowledge/service_catalog.json. Edit the lists below and re-run, or edit the JSON directly.

    python scripts/build_catalog.py
"""
import json
from pathlib import Path


def S(**k):
    return k


services = [
    S(id="RD-WEB", brand="Raya Digital", category="Web", name="Website design and development",
      naics=["541511", "541430"], delivery="in_house",
      keywords=["website", "web site", "web design", "website redesign", "web development", "wordpress", "landing page",
                "cms", "content management", "responsive", "mobile friendly", "seo", "ada website", "wcag", "section 508",
                "web portal"],
      description="Professional, mobile- and speed-optimized websites with lead capture, SSL, hosting and unlimited "
                  "maintenance. WCAG 2.1 AA build on request.",
      staffing=[["Project Manager", 16], ["UX/UI Designer", 40], ["Web Developer", 80], ["QA Tester", 16]]),
    S(id="RD-HOST", brand="Raya Digital", category="Web", name="Website hosting, maintenance and support",
      naics=["518210", "541519"], delivery="in_house",
      keywords=["hosting", "web hosting", "website maintenance", "maintenance", "updates", "ssl", "uptime",
                "managed hosting", "website support"],
      description="Managed hosting, SSL, backups, updates and unlimited edits for the life of the plan.",
      staffing=[["Web Developer", 8], ["Help Desk Specialist", 8]], unit="month"),
    S(id="RD-AIVOICE", brand="Raya Digital", category="AI and automation", name="AI receptionist: voice and chat agents",
      naics=["541511", "541519"], delivery="in_house",
      keywords=["chatbot", "chat bot", "virtual agent", "virtual assistant", "ai agent", "voice agent", "ivr", "call center",
                "answering service", "conversational ai", "live chat", "311", "missed call", "contact center"],
      description="24/7 AI agent for phone calls and website chat, missed-call text-back, lead capture and CRM notifications.",
      staffing=[["Project Manager", 12], ["AI/Automation Engineer", 60], ["QA Tester", 12]]),
    S(id="RD-CRM", brand="Raya Digital", category="CRM and marketing", name="CRM, appointment booking and lead management",
      naics=["541511", "541519"], delivery="in_house",
      keywords=["crm", "customer relationship", "contact management", "appointment", "scheduling", "booking",
                "lead management", "constituent management", "case management", "hubspot", "gohighlevel"],
      description="CRM and contact management, online appointment booking, lead nurturing and follow-up automations.",
      staffing=[["Project Manager", 12], ["CRM Consultant", 50], ["QA Tester", 8]]),
    S(id="RD-MKT", brand="Raya Digital", category="CRM and marketing", name="SMS, email and reputation marketing automation",
      naics=["541613", "541511"], delivery="in_house",
      keywords=["sms", "text messaging", "a2p", "10dlc", "mass notification", "email marketing", "newsletter",
                "email campaign", "reputation management", "google reviews", "review management", "sales funnel",
                "digital marketing", "social media", "marketing automation", "outreach"],
      description="Carrier-approved A2P 10DLC texting, email automations, review requests and responses, and sales funnels.",
      staffing=[["Digital Marketing Specialist", 40], ["CRM Consultant", 16]]),
    S(id="AD-DE", brand="ADAM Data Services", category="Data", name="Data engineering and data pipelines",
      naics=["541511", "518210", "541512"], delivery="in_house",
      keywords=["data engineering", "data pipeline", "etl", "elt", "data warehouse", "data lake", "lakehouse",
                "data integration", "snowflake", "databricks", "spark", "kafka", "airflow", "dbt", "redshift", "big data",
                "data migration", "data modernization", "master data", "api integration"],
      description="Design, build and run scalable data pipelines, ETL/ELT and cloud data warehouses (AWS, Snowflake, "
                  "Spark, Kafka, Airflow, dbt).",
      staffing=[["Project Manager", 40], ["Data Engineer", 320], ["Cloud/DevOps Engineer", 60], ["QA Tester", 40]]),
    S(id="AD-BI", brand="ADAM Data Services", category="Data", name="Data analytics, BI and dashboards",
      naics=["541511", "541519", "541611"], delivery="in_house",
      keywords=["dashboard", "business intelligence", "power bi", "tableau", "analytics", "reporting",
                "data visualization", "kpi", "performance management", "open data", "data analysis",
                "statistical analysis", "survey analysis"],
      description="Interactive dashboards, reports and analytics in Power BI, Tableau and Python; KPI design and open data.",
      staffing=[["Project Manager", 24], ["Business Analyst", 80], ["Data Analyst", 160]]),
    S(id="AD-DS", brand="ADAM Data Services", category="AI and automation", name="Data science and machine learning",
      naics=["541511", "541690"], delivery="in_house",
      keywords=["machine learning", "data science", "predictive", "forecasting", "statistical modeling", "nlp",
                "natural language", "computer vision", "artificial intelligence", "ai model", "anomaly detection",
                "fraud detection"],
      description="Predictive models, forecasting, NLP and computer vision, from exploratory analysis to production MLOps.",
      staffing=[["Project Manager", 32], ["Data Scientist/ML Engineer", 240], ["Data Engineer", 80]]),
    S(id="AD-GENAI", brand="ADAM Data Services", category="AI and automation",
      name="Generative AI, LLM agents and process automation",
      naics=["541511", "541512"], delivery="in_house",
      keywords=["generative ai", "genai", "llm", "large language model", "chatgpt", "openai", "copilot", "ai agents",
                "agentic", "rag", "retrieval", "automation", "rpa", "robotic process automation", "workflow automation",
                "document processing", "intelligent document", "ai strategy", "ai readiness", "ai governance"],
      description="LLM agents and retrieval-augmented assistants, workflow and document automation, AI strategy and "
                  "governance.",
      staffing=[["Project Manager", 32], ["AI/Automation Engineer", 200], ["Data Engineer", 40], ["QA Tester", 24]]),
    S(id="AD-CLOUD", brand="ADAM Data Services", category="Cloud", name="Cloud migration, architecture and DevOps",
      naics=["541512", "518210", "541519"], delivery="in_house",
      keywords=["cloud", "aws", "azure", "google cloud", "gcp", "cloud migration", "devops", "kubernetes", "docker",
                "terraform", "infrastructure as code", "ci/cd", "serverless", "containers", "cloud architecture",
                "modernization"],
      description="Cloud architecture and migration on AWS, Azure and GCP; Kubernetes, Docker, Terraform and CI/CD.",
      staffing=[["Project Manager", 32], ["Cloud/DevOps Engineer", 240], ["Cybersecurity Analyst", 24]]),
    S(id="AD-SW", brand="ADAM Data Services", category="Software", name="Custom software and web application development",
      naics=["541511"], delivery="in_house",
      keywords=["software development", "application development", "web application", "custom software", "mobile app",
                "app development", "react", "node", "python", "api", "database application", "application modernization",
                "legacy modernization", "software", "programming", "full stack"],
      description="Custom web and data applications (React, Node.js, Python, PostgreSQL, MongoDB, GraphQL), APIs and "
                  "modernization.",
      staffing=[["Project Manager", 40], ["Business Analyst", 40], ["Software Developer", 320], ["QA Tester", 60]]),
    S(id="AD-SF", brand="ADAM Data Services", category="CRM and marketing", name="Salesforce implementation and support",
      naics=["541511", "541512"], delivery="bench",
      keywords=["salesforce", "sfdc", "service cloud", "sales cloud", "experience cloud", "apex", "lightning",
                "crm implementation"],
      description="Salesforce configuration, Apex/Lightning development and integration by a 10-year Salesforce "
                  "architect (bench).",
      staffing=[["Project Manager", 24], ["Salesforce Consultant", 200], ["QA Tester", 24]]),
    S(id="AD-IOT", brand="ADAM Data Services", category="IoT", name="IoT and control-system data integration",
      naics=["541512", "541519"], delivery="in_house",
      keywords=["iot", "internet of things", "sensor", "telemetry", "scada", "mqtt", "opc-ua", "plc", "hmi", "smart city",
                "smart building", "aws iot", "azure iot", "edge", "industrial data"],
      description="Connect PLCs, HMIs and sensors over MQTT/OPC-UA to cloud analytics (AWS IoT Core, Azure IoT Hub).",
      staffing=[["Project Manager", 24], ["IoT/Controls Engineer", 160], ["Data Engineer", 40]]),
    S(id="AD-VR", brand="ADAM Data Services", category="Immersive", name="VR and immersive training simulations",
      naics=["541511", "611420"], delivery="in_house",
      keywords=["virtual reality", "augmented reality", "xr", "immersive", "simulation", "3d", "unity", "webxr",
                "training simulation", "serious game"],
      description="VR/AR training and career simulations in Unity, Three.js and WebXR.",
      staffing=[["Project Manager", 24], ["Software Developer", 200], ["UX/UI Designer", 60]]),
    S(id="AD-CONS", brand="ADAM Data Services", category="Consulting",
      name="IT consulting, data strategy and digital transformation",
      naics=["541512", "541611", "541690"], delivery="in_house",
      keywords=["consulting", "it consulting", "digital transformation", "data strategy", "it strategy", "assessment",
                "roadmap", "data governance", "data management plan", "requirements", "business analysis",
                "technology assessment", "feasibility study", "it planning", "process improvement"],
      description="Current-state assessments, data and AI strategy, governance, requirements and transformation roadmaps.",
      staffing=[["Project Manager", 24], ["Business Analyst", 120], ["Data Engineer", 24]]),
    S(id="AD-TRAIN", brand="ADAM Data Services", category="Consulting", name="IT, data and AI training",
      naics=["611420"], delivery="in_house",
      keywords=["workshop", "upskilling", "curriculum", "instructor", "data literacy", "ai training", "course",
                "it training", "technology training"],
      description="Instructor-led workshops on data, cloud and AI tools for staff and students.",
      staffing=[["Technical Trainer", 60], ["Project Manager", 8]]),
]
packages = [
    {"id": "RD-PKG-WEB", "service_id": "RD-WEB", "name": "Professional Website Package", "monthly_usd": 99,
     "setup_usd": 499, "setup_note": "launch special waives the $499 build fee",
     "includes": "Custom website, A2P 10DLC registration, SSL, hosting, unlimited maintenance and edits"},
    {"id": "RD-PKG-AI", "service_id": "RD-AIVOICE", "name": "AI and Automation Bundle", "monthly_usd": 299,
     "setup_usd": 499, "setup_note": "launch special waives the $499 build fee",
     "includes": "Website package plus 24/7 AI voice and chat agent, missed-call text-back, automated Google review "
                 "responses"},
    {"id": "RD-PKG-WA", "service_id": "RD-MKT", "name": "WhatsApp Business add-on", "monthly_usd": 20, "setup_usd": 0,
     "includes": "WhatsApp Business connected to the lead inbox"},
]
# Work the company does not do in-house: a match here means "teaming partner needed" or "no bid".
not_offered = ["security operations center", "penetration testing", "network cabling", "structured cabling",
               "hardware", "laptops", "desktops", "servers", "printers", "telephone system", "radio", "erp", "sap",
               "oracle ebs", "workday", "gis", "24/7 help desk", "staff augmentation", "cleared personnel",
               "top secret", "ts/sci", "license renewal", "licence renewal", "software license", "licenses",
               "subscription renewal", "help desk staffing"]

for s in services:
    s["default_staffing"] = [{"labor_category": r, "hours": h} for r, h in s.pop("staffing")]
    s.setdefault("unit", "project")
out = {"note": "Raya Digital / ADAM Data Services services. default_staffing is a starting estimate for a small "
               "project; the pricing analyst scales the hours to the scope.",
       "services": services, "packages": packages, "not_offered": not_offered}
path = Path(__file__).resolve().parent.parent / "knowledge" / "service_catalog.json"
path.write_text(json.dumps(out, indent=1), encoding="utf-8")
print(len(services), "services written to", path)
