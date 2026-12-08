-- Project Identity & Branding Columns (Supabase SQL Migration)
ALTER TABLE public.projects
ADD COLUMN IF NOT EXISTS logo_url TEXT,
ADD COLUMN IF NOT EXISTS website_url TEXT,
ADD COLUMN IF NOT EXISTS twitter_url TEXT,
ADD COLUMN IF NOT EXISTS telegram_url TEXT,
ADD COLUMN IF NOT EXISTS verified_badge BOOLEAN DEFAULT FALSE;
