# Google OAuth 2.0 & OpenID Connect Setup Guide for ResearchOS

This document provides instructions for configuring Google OAuth 2.0 with PKCE and OpenID Connect (OIDC) for ResearchOS.

---

## 1. Google Cloud Console Setup

1. Go to the [Google Cloud Console](https://console.cloud.google.com/).
2. Create a new project (e.g. `ResearchOS-Production` or `ResearchOS-Dev`).
3. In the navigation menu, select **APIs & Services** > **OAuth consent screen**.
   - Choose **External** (or **Internal** if using Google Workspace organization).
   - Fill in **App name**: `ResearchOS`
   - Fill in **User support email** and **Developer contact information**.
   - Under **Scopes**, add:
     - `openid`
     - `https://www.googleapis.com/auth/userinfo.email`
     - `https://www.googleapis.com/auth/userinfo.profile`
   - Save and continue.

---

## 2. Create OAuth 2.0 Client Credentials

1. In **APIs & Services**, select **Credentials**.
2. Click **+ CREATE CREDENTIALS** > **OAuth client ID**.
3. Select **Application type**: **Web application**.
4. Configure Name: `ResearchOS Web Client`.
5. Under **Authorized JavaScript origins**, add:
   - Development: `http://localhost:5173`
   - Production: `https://your-domain.com`
6. Under **Authorized redirect URIs**, add:
   - Development: `http://localhost:8000/api/v1/auth/google/callback`
   - Production: `https://api.your-domain.com/api/v1/auth/google/callback`
7. Click **Create** and copy your **Client ID** and **Client Secret**.

---

## 3. Environment Variables Configuration

Add the credentials to your environment (`.env` or root configuration):

```env
# Google OAuth 2.0 (Authentication)
GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=your-client-secret
GOOGLE_REDIRECT_URI=http://localhost:8000/api/v1/auth/google/callback

# Session Security
SESSION_SECRET=generate-a-secure-random-32-byte-hex-string
SESSION_COOKIE_NAME=researchos_session
SESSION_MAX_AGE_SECONDS=604800

# Service URLs
FRONTEND_URL=http://localhost:5173
BACKEND_URL=http://localhost:8000
```

> [!IMPORTANT]
> The **Google OAuth 2.0 Client ID / Secret** authenticates users logging into ResearchOS via Google OIDC.
> This is strictly separate from the **Gemini API Key** (`GEMINI_API_KEY`), which powers LLM generation and vector embeddings.
