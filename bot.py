
import discord
from discord.ext import commands, tasks
from discord import app_commands
import sqlite3
import os
import random
import asyncio
import datetime

# ==========================================
# 千月 // CHIZUKI
# CONFIGURATION
# ==========================================

TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise RuntimeError("Token Discord introuvable !")

COLOR = discord.Color.from_rgb(220, 40, 65)

# Identifiants de ton serveur
TEMP_VOICE_CHANNEL_ID = 1582134278685335724
TEMP_CATEGORY_ID = 1540038733099966474

# ==========================================
# BASE DE DONNEES
# ==========================================

db = sqlite3.connect("chizuki.db")
cursor = db.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS profiles (
    user_id INTEGER PRIMARY KEY,
    xp INTEGER DEFAULT 0,
    level INTEGER DEFAULT 1,
    messages INTEGER DEFAULT 0
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS temp_voice_channels (
    channel_id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL
)
""")
