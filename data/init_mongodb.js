/**
 * AYUSHBridge MongoDB Initialization Script
 * Database: ayushbridge_access_ai_db
 * Standard Port: 27017
 * 
 * Usage:
 *   mongosh mongodb://127.0.0.1:27017/ayushbridge_access_ai_db init_mongodb.js
 *   or load in MongoDB Compass / Claude Web Sandbox
 */

// 1. Switch to dedicated Access & AI Database
db = db.getSiblingDB("ayushbridge_access_ai_db");
print("Connecting to database: " + db.getName());

// -----------------------------------------------------------------------------
// COLLECTION 1: access_emails
// Stores access credentials, login alerts, password reset tokens, and invites
// -----------------------------------------------------------------------------
if (!db.getCollectionNames().includes("access_emails")) {
  db.createCollection("access_emails", {
    validator: {
      $jsonSchema: {
        bsonType: "object",
        required: ["email_id", "email_type", "recipient_email", "subject", "created_at"],
        properties: {
          email_id: {
            bsonType: "string",
            description: "Unique email identifier (e.g., eml-2026-0001)"
          },
          email_type: {
            enum: ["welcome_access", "password_reset", "login_alert", "account_status_change", "practitioner_verification"],
            description: "Classification of access communication"
          },
          recipient_email: {
            bsonType: "string",
            description: "Target practitioner or administrator email"
          },
          recipient_name: {
            bsonType: "string"
          },
          recipient_role: {
            bsonType: "string"
          },
          subject: {
            bsonType: "string"
          },
          body_text: {
            bsonType: "string"
          },
          status: {
            enum: ["delivered", "queued", "simulated", "failed"],
            description: "Delivery state"
          },
          facility_name: {
            bsonType: "string"
          },
          metadata: {
            bsonType: "object"
          },
          created_at: {
            bsonType: "string"
          }
        }
      }
    }
  });
  print("[+] Created collection 'access_emails' with JSON Schema validation");
}

// Indexes for access_emails
db.access_emails.createIndex({ recipient_email: 1 }, { name: "idx_recipient_email" });
db.access_emails.createIndex({ email_type: 1 }, { name: "idx_email_type" });
db.access_emails.createIndex({ created_at: -1 }, { name: "idx_created_at_desc" });
print("[+] Created indexes for 'access_emails'");

// -----------------------------------------------------------------------------
// COLLECTION 2: ai_assistant_chats
// Stores clinical AI conversation turns, grounded concepts, and latency
// -----------------------------------------------------------------------------
if (!db.getCollectionNames().includes("ai_assistant_chats")) {
  db.createCollection("ai_assistant_chats", {
    validator: {
      $jsonSchema: {
        bsonType: "object",
        required: ["interaction_id", "session_id", "user_id", "question", "response", "created_at"],
        properties: {
          interaction_id: {
            bsonType: "string",
            description: "Unique interaction turn identifier"
          },
          session_id: {
            bsonType: "string",
            description: "Multi-turn session identifier"
          },
          user_id: {
            bsonType: "string",
            description: "Authenticated practitioner user ID"
          },
          user_name: {
            bsonType: "string"
          },
          user_role: {
            bsonType: "string"
          },
          question: {
            bsonType: "string",
            description: "User clinical prompt"
          },
          response: {
            bsonType: "string",
            description: "Grounded terminology response"
          },
          grounding_status: {
            enum: ["success", "no_match", "ambiguous", "error"]
          },
          retrieval_algorithm: {
            bsonType: "string"
          },
          response_time_ms: {
            bsonType: "double"
          },
          retrieved_concepts: {
            bsonType: "array",
            description: "Array of grounded NAMASTE and ICD-11 TM2 code objects"
          },
          created_at: {
            bsonType: "string"
          }
        }
      }
    }
  });
  print("[+] Created collection 'ai_assistant_chats' with JSON Schema validation");
}

// Indexes for ai_assistant_chats
db.ai_assistant_chats.createIndex({ session_id: 1, created_at: -1 }, { name: "idx_session_timeline" });
db.ai_assistant_chats.createIndex({ user_id: 1 }, { name: "idx_user_chats" });
db.ai_assistant_chats.createIndex({ "retrieved_concepts.namaste_code": 1 }, { name: "idx_retrieved_code" });
print("[+] Created indexes for 'ai_assistant_chats'");

// -----------------------------------------------------------------------------
// 3. Seed Sample Records
// -----------------------------------------------------------------------------
db.access_emails.deleteMany({ email_id: { $in: ["eml-seed-000", "eml-seed-001", "eml-seed-002", "eml-seed-003"] } });

db.access_emails.insertMany([
  {
    email_id: "eml-seed-000",
    email_type: "welcome_access",
    recipient_email: "mbharathchandrareddy13@gmail.com",
    recipient_name: "Bharath Chandra Reddy",
    recipient_role: "admin",
    subject: "AYUSHBridge Executive Access & Platform Master Credentials",
    body_text: "Welcome Bharath Chandra Reddy. Your master administrator credentials have been provisioned with full platform governance, database inspection, and clinical dual-coding authority. Initial Password: bobby123",
    status: "delivered",
    facility_name: "AYUSHBridge Central Informatics & Research Directorate",
    metadata: {
      user_id: "usr-bharath-01",
      role: "admin",
      security_level: "SuperAdmin",
      delivery_channel: "SMTP/MongoDB_Audit"
    },
    created_at: new Date().toISOString()
  },
  {
    email_id: "eml-seed-001",
    email_type: "welcome_access",
    recipient_email: "a.sharma@ayushbridge.org",
    recipient_name: "Dr. Amit Sharma",
    recipient_role: "ayush_practitioner",
    subject: "AYUSHBridge Access Granted - Clinical Vaidya Workspace",
    body_text: "Welcome Dr. Amit Sharma. Your AYUSHBridge clinician account has been provisioned with Ayurveda NAMASTE and ICD-11 TM2 dual-coding privileges.",
    status: "delivered",
    facility_name: "All India Institute of Ayurveda (AIIA), New Delhi",
    metadata: {
      system: "Ayurveda",
      abdm_facility_id: "IN-DEL-AIIA-01",
      delivery_channel: "SMTP/MongoDB_Audit"
    },
    created_at: new Date().toISOString()
  },
  {
    email_id: "eml-seed-002",
    email_type: "welcome_access",
    recipient_email: "admin@ayushbridge.org",
    recipient_name: "System Administrator",
    recipient_role: "admin",
    subject: "AYUSHBridge Platform Governance Access Credentials",
    body_text: "SuperAdmin access activated with database inspection, AI telemetry monitoring, and mapping governance privileges.",
    status: "delivered",
    facility_name: "Ministry of AYUSH Informatics Directorate",
    metadata: {
      system: "National AYUSH Grid",
      abdm_facility_id: "IN-MOHFW-AYUSH-GOV",
      delivery_channel: "SMTP/MongoDB_Audit"
    },
    created_at: new Date().toISOString()
  },
  {
    email_id: "eml-seed-003",
    email_type: "password_reset",
    recipient_email: "k.swaminathan@ayushbridge.org",
    recipient_name: "Prof. K. Swaminathan",
    recipient_role: "terminology_expert",
    subject: "AYUSHBridge Security: One-Time Password Reset Token",
    body_text: "A password reset request was initiated. Verification token: rst-7f89b12a9c334d.",
    status: "delivered",
    facility_name: "National Institute of Siddha (NIS), Chennai",
    metadata: {
      token_id: "rst-7f89b12a9c334d",
      expires_hours: 2
    },
    created_at: new Date().toISOString()
  }
]);

db.ai_assistant_chats.deleteMany({ interaction_id: { $in: ["ai-seed-001", "ai-seed-002"] } });

db.ai_assistant_chats.insertMany([
  {
    interaction_id: "ai-seed-001",
    session_id: "sess-default-01",
    user_id: "usr-001",
    user_name: "Dr. Amit Sharma",
    user_role: "ayush_practitioner",
    question: "Explain Amavata in Ayurveda and its corresponding TM2 code.",
    response: "Amavata is an Ayurvedic clinical entity characterized by the simultaneous vitiation of Vata dosha and accumulation of Ama (metabolic toxins) in the sandhi (joints). In WHO ICD-11 Chapter 26 (Traditional Medicine Module 2), it maps directly to TM2 code 'TM2-AYU-0452'.",
    grounding_status: "success",
    retrieval_algorithm: "hybrid_fts5_trigram",
    response_time_ms: 4.2,
    retrieved_concepts: [
      {
        namaste_code: "AYU-MOR-0452",
        namaste_display: "Amavata",
        native_script: "आमवात",
        system: "Ayurveda",
        icd11_tm2_code: "TM2-AYU-0452",
        icd11_tm2_display: "Amavata [Ayurveda]",
        biomedical_code: "FA20",
        biomedical_display: "Rheumatoid arthritis",
        confidence: 0.98,
        match_strategy: "exact_code"
      }
    ],
    created_at: new Date().toISOString()
  },
  {
    interaction_id: "ai-seed-002",
    session_id: "sess-default-01",
    user_id: "usr-001",
    user_name: "Dr. Amit Sharma",
    user_role: "ayush_practitioner",
    question: "What is the TM2 code for Shaqiqa in Unani?",
    response: "In Unani Medicine, Shaqiqa (شقیقہ) represents unilateral paroxysmal hemicrania (migraine). In WHO ICD-11 TM2, it corresponds to concept code 'TM2-UNA-0112' and crosswalks to biomedical ICD-11 MMS '8A80' (Migraine).",
    grounding_status: "success",
    retrieval_algorithm: "exact_code",
    response_time_ms: 3.8,
    retrieved_concepts: [
      {
        namaste_code: "UNA-MOR-0112",
        namaste_display: "Shaqiqa",
        native_script: "شقیقہ",
        system: "Unani",
        icd11_tm2_code: "TM2-UNA-0112",
        icd11_tm2_display: "Shaqiqa [Unani]",
        biomedical_code: "8A80",
        biomedical_display: "Migraine",
        confidence: 1.0,
        match_strategy: "exact_code"
      }
    ],
    created_at: new Date().toISOString()
  }
]);

print("=================================================");
print("  AYUSHBridge MongoDB Setup Complete!");
print("  Database: " + db.getName());
print("  access_emails total: " + db.access_emails.countDocuments());
print("  ai_assistant_chats total: " + db.ai_assistant_chats.countDocuments());
print("=================================================");
