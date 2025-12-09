# Railway Deployment Guide

This guide will help you deploy the LID Inventory application on Railway.com

## Prerequisites

1. **GitHub Account** - Your code needs to be pushed to a GitHub repository
2. **Railway Account** - Sign up at https://railway.app
3. **Git** - For pushing code to GitHub

## Step 1: Prepare Your Code

All necessary files have been created:
- ✅ `Procfile` - Tells Railway how to run the app
- ✅ `runtime.txt` - Specifies Python version
- ✅ `wsgi.py` - WSGI entry point for production
- ✅ `requirements.txt` - Updated with production dependencies

## Step 2: Push Code to GitHub

1. Open PowerShell in your project directory
2. Initialize and push to GitHub:

```powershell
# If not already a git repo
git init
git add .
git commit -m "Prepare for Railway deployment"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/lid-inventory.git
git push -u origin main
```

**Note:** Replace `YOUR_USERNAME` with your actual GitHub username and ensure you've created the repository on GitHub.

## Step 3: Deploy on Railway

1. **Go to Railway.app**
   - Visit https://railway.app
   - Sign in with your GitHub account (or create account)

2. **Create New Project**
   - Click "New Project"
   - Select "Deploy from GitHub repo"
   - Authorize Railway to access your GitHub repositories
   - Select `lid-inventory` repository

3. **Configure Environment Variables**
   - Railway will automatically detect `Procfile`
   - You need to set environment variables for production:
   
   In Railway Dashboard → Project Settings → Variables:
   
   ```
   SECRET_KEY=your-very-secure-random-key-here
   RAILWAY_ENVIRONMENT=production
   ```
   
   **Optional (for PostgreSQL):**
   If you want to use PostgreSQL instead of SQLite:
   - Add a PostgreSQL plugin from Railway dashboard
   - The `DATABASE_URL` will be automatically set

4. **Deploy**
   - Railway will automatically build and deploy
   - Wait for the deployment to complete
   - You'll see your app URL (e.g., `lid-inventory.up.railway.app`)

## Step 4: Post-Deployment

### Initialize Database

Once deployed, you need to create the initial database tables:

1. In Railway Dashboard, click on your project
2. Go to "Deployments" tab
3. Click the most recent deployment
4. In the "Logs" tab, verify it's running without errors

### Create Admin User (Optional)

If you need to create an admin user, you can:
- Use the `create_users.py` script locally with your database connection
- Or access your Railway PostgreSQL database directly

## Environment Variables Explained

| Variable | Purpose | Example |
|----------|---------|---------|
| `SECRET_KEY` | Session encryption key | `abc123xyz789` |
| `DATABASE_URL` | PostgreSQL connection (auto-set) | `postgresql://user:pass@host/db` |
| `PORT` | Server port (auto-set by Railway) | `5000` |

## Troubleshooting

### App won't start
- Check logs in Railway Dashboard
- Ensure all dependencies are in `requirements.txt`
- Verify `Procfile` syntax is correct

### Database errors
- For SQLite: Database file will be created automatically
- For PostgreSQL: Ensure `DATABASE_URL` is set correctly
- Run migrations if needed (currently not needed for this app)

### File upload issues
- Railway containers are ephemeral (files don't persist)
- Consider using a cloud storage service like AWS S3 or Railway's disk storage

## Domain Configuration

To use a custom domain:
1. In Railway Dashboard → Project Settings → Domains
2. Add your custom domain
3. Update DNS records as shown in Railway

## Useful Links

- Railway Documentation: https://docs.railway.app
- Flask Deployment: https://flask.palletsprojects.com/deployment
- Your App URL will be shown in Railway Dashboard

## Important Security Notes

⚠️ **Before deploying:**
1. Change `SECRET_KEY` in production (don't use the default)
2. Update any hardcoded credentials
3. Use environment variables for sensitive data
4. Consider using PostgreSQL instead of SQLite for better performance

## Local Testing Before Deployment

To test locally with production settings:

```powershell
# Install production dependencies
pip install -r requirements.txt

# Run with production-like settings
$env:SECRET_KEY="test-key"
python wsgi.py
```

Visit `http://localhost:5000` to test.
