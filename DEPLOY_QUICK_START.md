# Quick Start: Deploying to Railway

## 5-Minute Setup

### 1. Push to GitHub
```powershell
cd C:\Users\vikto\OneDrive\Desktop\lid\lid-inventory
git add .
git commit -m "Ready for Railway deployment"
git push
```

### 2. Connect Railway
1. Go to https://railway.app
2. Click "New Project" → "Deploy from GitHub repo"
3. Select your `lid-inventory` repository
4. Railway automatically detects and configures your app

### 3. Set Environment Variables
In Railway Dashboard → Project → Variables:
- `SECRET_KEY` = Generate a random string (use Python: `import secrets; secrets.token_hex(32)`)

That's it! Your app will deploy automatically.

### 4. Access Your App
- Railway gives you a URL like `lid-inventory-production.up.railway.app`
- Your app is live!

## Full Instructions
See `RAILWAY_DEPLOYMENT.md` for detailed setup and troubleshooting.

## Important Files for Deployment
- ✅ `Procfile` - How to run your app
- ✅ `runtime.txt` - Python version
- ✅ `wsgi.py` - Production entry point
- ✅ `requirements.txt` - All dependencies
- ✅ `app.py` - Updated with environment variable support
