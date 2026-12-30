import discord
from discord.ext import commands, tasks
from discord import app_commands
f
import sqlite3
import os
import datetime
import asyncio
import re
import random

from tickets import setup_ticket_system
from recruitment import setup_recruitment_system

# ==========================================
# 千月 // CHIZUKI
# CONFIGURATION
# ==========================================

TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise RuntimeError("Token Discord introuvable !")

COLOR = discord.Color.from_rgb(220, 40, 65)

# ==========================================
# BASE DE DONNEES
# ==========================================

db = sqlite3.connect("chizuki.db")
cursor = db.cursor()

# Schéma multi-serveurs et migrations non destructives.
LEGACY_MAIN_GUILD_ID = 1524042700289212538

cursor.execute("""
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id INTEGER PRIMARY KEY,
    temp_voice_channel_id INTEGER,
    temp_category_id INTEGER,
    afk_channel_id INTEGER,
    level_channel_id INTEGER,
    arrival_channel_id INTEGER,
    departure_channel_id INTEGER,
    sanction_channel_id INTEGER,
    sanction_request_channel_id INTEGER,
    staff_role_ids TEXT NOT NULL DEFAULT '',
    reviewer_role_ids TEXT NOT NULL DEFAULT '',
    level_roles TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0
)
""")

def _table_columns(table):
    cursor.execute(f"PRAGMA table_info({table})")
    return {row[1] for row in cursor.fetchall()}

def _ensure_column(table, column, declaration):
    if column not in _table_columns(table):
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")

# Profils XP : migration de l'ancien profil global vers le serveur historique.
cursor.execute("""
CREATE TABLE IF NOT EXISTS profiles (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    xp INTEGER DEFAULT 0,
    level INTEGER DEFAULT 1,
    messages INTEGER DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
)
""")
if "guild_id" not in _table_columns("profiles"):
    cursor.execute("ALTER TABLE profiles RENAME TO profiles_legacy")
    cursor.execute("""
        CREATE TABLE profiles (
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1,
            messages INTEGER DEFAULT 0,
            PRIMARY KEY (guild_id, user_id)
        )
    """)
    cursor.execute("""
        INSERT OR IGNORE INTO profiles (guild_id, user_id, xp, level, messages)
        SELECT ?, user_id, xp, level, messages FROM profiles_legacy
    """, (LEGACY_MAIN_GUILD_ID,))
    cursor.execute("DROP TABLE profiles_legacy")

# Vocaux temporaires : rattachement au serveur historique pour les anciens enregistrements.
cursor.execute("""
CREATE TABLE IF NOT EXISTS temp_voice_channels (
    channel_id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    guild_id INTEGER
)
""")
_ensure_column("temp_voice_channels", "guild_id", "INTEGER")
cursor.execute(
    "UPDATE temp_voice_channels SET guild_id = ? WHERE guild_id IS NULL",
    (LEGACY_MAIN_GUILD_ID,)
)

# Panneaux persistants séparés par serveur.
if "guild_id" not in _table_columns("permanent_panels") if "permanent_panels" in {
    row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
} else False:
    cursor.execute("ALTER TABLE permanent_panels RENAME TO permanent_panels_legacy")
    cursor.execute("""
        CREATE TABLE permanent_panels (
            guild_id INTEGER NOT NULL,
            panel_name TEXT NOT NULL,
            channel_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            PRIMARY KEY (guild_id, panel_name)
        )
    """)
    cursor.execute("""
        INSERT OR IGNORE INTO permanent_panels
        (guild_id, panel_name, channel_id, message_id)
        SELECT ?, panel_name, channel_id, message_id FROM permanent_panels_legacy
    """, (LEGACY_MAIN_GUILD_ID,))
    cursor.execute("DROP TABLE permanent_panels_legacy")
else:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS permanent_panels (
            guild_id INTEGER NOT NULL,
            panel_name TEXT NOT NULL,
            channel_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            PRIMARY KEY (guild_id, panel_name)
        )
    """)

# Valeurs historiques préchargées uniquement sur le serveur d'origine.
cursor.execute("""
INSERT OR IGNORE INTO guild_config (
    guild_id, temp_voice_channel_id, temp_category_id,
    arrival_channel_id, departure_channel_id,
    sanction_channel_id, sanction_request_channel_id,
    staff_role_ids, reviewer_role_ids, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
""", (
    LEGACY_MAIN_GUILD_ID,
    1582134278685335724, 1540038733099966474,
    1540031920015155240, 1540032204652941322,
    1572625953505550376, 1582158064793030766,
    "1524042781377691748,1529882190509379705,1530255238366494832",
    "1524042781377691748,1529882190509379705",
    int(datetime.datetime.now(datetime.timezone.utc).timestamp())
))
db.commit()

def get_guild_config(guild_id):
    cursor.execute("SELECT * FROM guild_config WHERE guild_id = ?", (guild_id,))
    row = cursor.fetchone()
    if row is None:
        return {}
    keys = [item[1] for item in cursor.execute("PRAGMA table_info(guild_config)").fetchall()]
    return dict(zip(keys, row))




def save_guild_config(guild_id, **values):
    allowed = {
        "temp_voice_channel_id", "temp_category_id", "afk_channel_id",
        "level_channel_id", "arrival_channel_id", "departure_channel_id",
        "sanction_channel_id", "sanction_request_channel_id",
        "staff_role_ids", "reviewer_role_ids", "level_roles"
    }

    values = {
        key: value
        for key, value in values.items()
        if key in allowed
    }

    # Récupération de la configuration existante
    current = get_guild_config(guild_id)

    # Valeurs par défaut pour toutes les colonnes
    defaults = {
        "temp_voice_channel_id": None,
        "temp_category_id": None,
        "afk_channel_id": None,
        "level_channel_id": None,
        "arrival_channel_id": None,
        "departure_channel_id": None,
        "sanction_channel_id": None,
        "sanction_request_channel_id": None,
        "staff_role_ids": "",
        "reviewer_role_ids": "",
        "level_roles": ""
    }

    # Fusion des valeurs existantes et des valeurs par défaut
    config = defaults.copy()

    for key in defaults:
        if current.get(key) is not None:
            config[key] = current[key]

    # Application des modifications demandées
    config.update(values)

    # Vérification des colonnes réellement présentes dans SQLite
    cursor.execute("PRAGMA table_info(guild_config)")
    table_columns = {
        row[1]: row
        for row in cursor.fetchall()
    }

    columns = [
        key for key in defaults
        if key in table_columns
    ]

    # Construction de l'insertion
    insert_columns = ["guild_id"] + columns + ["updated_at"]

    payload = (
        [guild_id]
        + [config[key] for key in columns]
        + [int(datetime.datetime.now(datetime.timezone.utc).timestamp())]
    )

    update_sql = ", ".join(
        f"{key} = excluded.{key}"
        for key in columns
    )

    cursor.execute(
        f"""
        INSERT INTO guild_config ({", ".join(insert_columns)})
        VALUES ({", ".join("?" for _ in insert_columns)})
        ON CONFLICT(guild_id) DO UPDATE SET
        {update_sql},
        updated_at = excluded.updated_at
        """,
        payload
    )

    db.commit()



def _parse_ids(raw):
    return {
        int(value)
        for value in (raw or "").split(",")
        if value.strip().isdigit()
    }


def get_configured_roles(guild_id, key):
    return _parse_ids(get_guild_config(guild_id).get(key))


def get_level_roles(guild_id):
    result = {}
    raw = get_guild_config(guild_id).get("level_roles") or ""

    for item in raw.split(","):
        if ":" in item:
            level, role_id = item.split(":", 1)

            if level.isdigit() and role_id.isdigit():
                result[int(level)] = int(role_id)

    return result


def get_profile(guild_id, user_id):
    cursor.execute(
        "SELECT xp, level, messages FROM profiles WHERE guild_id = ? AND user_id = ?",
        (guild_id, user_id)
    )

    result = cursor.fetchone()

    if result is None:
        cursor.execute(
            "INSERT INTO profiles (guild_id, user_id) VALUES (?, ?)",
            (guild_id, user_id)
        )
        db.commit()
        return 0, 1, 0

    return result


temp_channels = {}
mute_tasks = {}
persistent_view_registered = False
AFK_MUTE_DELAY = 600

# ==========================================
# CONFIGURATION DU BOT
# ==========================================

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
intents.voice_states = True

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)


# ==========================================
# DEMARRAGE
# ==========================================

@bot.event
async def on_ready():
    global persistent_view_registered

    print("--------------------------------")
    print(f"千月 // Chizuki connectée : {bot.user}")
    print("--------------------------------")

    # Récupération des vocaux après redémarrage
    cursor.execute(
        "SELECT channel_id, owner_id FROM temp_voice_channels"
    )

    temp_channels.clear()
    temp_channels.update(dict(cursor.fetchall()))

    # Enregistrement des panneaux persistants
    if not persistent_view_registered:
        bot.add_view(VoicePanel())
        bot.add_view(SanctionPanelView())
        bot.add_view(SanctionReviewView())
        bot.add_view(GuildSetupPanel())

        persistent_view_registered = True

    # Récupération du panneau permanent des sanctions
    cursor.execute("""
        SELECT guild_id, channel_id, message_id
        FROM permanent_panels
        WHERE panel_name = ?
    """, ("sanctions",))
    for guild_id, channel_id, message_id in cursor.fetchall():
        channel = bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(channel_id)
            except discord.HTTPException:
                channel = None
        if channel:
            try:
                await channel.fetch_message(message_id)
                print(f"Panneau des sanctions récupéré pour {guild_id}.")
            except discord.NotFound:
                print(f"Panneau introuvable sur {guild_id}. Utilise /panel-sanctions.")
            except discord.HTTPException as error:
                print(f"Erreur récupération panneau : {error}")

    if not check_temporary_bans.is_running():
        check_temporary_bans.start()

    try:
        synced = await bot.tree.sync()
        print(f"{len(synced)} commandes synchronisées.")
        print(f"{len(temp_channels)} vocaux temporaires récupérés.")
        print("Panneaux persistants enregistrés.")

    except Exception as error:
        print(f"Erreur de synchronisation : {error}")
# ==========================================
# SYSTEME XP & NIVEAUX
# ==========================================

@bot.event
async def on_message(message):

    # Ignorer les bots et les messages privés
    if message.author.bot or message.guild is None:
        return

    user_id = message.author.id

    # Récupération du profil
    xp, level, messages = get_profile(message.guild.id, user_id)

    # Gain d'XP aléatoire
    xp += random.randint(5, 15)
    messages += 1

    # Salon des annonces de niveaux
    guild_config = get_guild_config(message.guild.id)
    level_channel_id = guild_config.get("level_channel_id")
    level_channel = message.guild.get_channel(level_channel_id) if level_channel_id else None
    level_roles = get_level_roles(message.guild.id)

    # ==========================================
    # GESTION DES PASSAGES DE NIVEAUX
    # ==========================================

    while xp >= level * 100:

        xp -= level * 100
        level += 1

        # ======================================
        # ATTRIBUTION DES ROLES SPECIAUX
        # ======================================

        reward_role = None

        if level in level_roles:

            role_id = level_roles[level]
            reward_role = message.guild.get_role(role_id)

            if reward_role:

                try:
                    await message.author.add_roles(
                        reward_role,
                        reason=f"Récompense du niveau {level}"
                    )

                    print(
                        f"[XP] {message.author} a obtenu "
                        f"le rôle {reward_role.name}."
                    )

                except discord.Forbidden:
                    print(
                        "[XP] Impossible d'attribuer le rôle. "
                        "Vérifie les permissions et la hiérarchie."
                    )

                except discord.HTTPException as error:
                    print(f"[XP] Erreur de rôle : {error}")

            else:
                print(f"[XP] Rôle introuvable : {role_id}")

        # ======================================
        # ANNONCE DU NOUVEAU NIVEAU
        # ======================================

        if level_channel:

            embed = discord.Embed(
                title="🌸 NOUVEAU NIVEAU !",
                description=(
                    f"Félicitations {message.author.mention} !\n\n"
                    f"Tu viens de passer au **niveau {level}** !\n\n"
                    "Continue ton aventure avec Chizuki !"
                ),
                color=COLOR
            )

            embed.set_thumbnail(
                url=message.author.display_avatar.url
            )

            # Afficher la récompense obtenue
            if reward_role:

                embed.add_field(
                    name="🎁 Récompense débloquée",
                    value=f"Tu obtiens le rôle {reward_role.mention} !",
                    inline=False
                )

            embed.set_footer(
                text="千月 // CHIZUKI • Système XP"
            )

            try:
                await level_channel.send(embed=embed)

            except discord.Forbidden:
                print("[XP] Impossible d'envoyer l'annonce.")

            except discord.HTTPException as error:
                print(f"[XP] Erreur d'annonce : {error}")

    # ==========================================
    # SAUVEGARDE DES DONNEES
    # ==========================================

    cursor.execute("""
        UPDATE profiles
        SET xp = ?, level = ?, messages = ?
        WHERE guild_id = ? AND user_id = ?
    """, (xp, level, messages, message.guild.id, user_id))

    db.commit()

    # Conservation des commandes du bot
    await bot.process_commands(message)


# ==========================================
# COMMANDE HELP
# ==========================================

@bot.tree.command(
    name="help",
    description="Afficher les commandes de Chizuki"
)
async def help_command(interaction: discord.Interaction):

    embed = discord.Embed(
        title="千月 // CHIZUKI",
        description="Bienvenue dans mon univers.",
        color=COLOR
    )

    embed.add_field(
        name="🌸 Général",
        value=(
            "`/ping` Vérifier le fonctionnement\n"
            "`/profil` Voir son profil\n"
            "`/leaderboard` Classement XP"
        ),
        inline=False
    )

    embed.add_field(
        name="🛠️ Administration",
        value="`/addxp` Ajouter de l'XP",
        inline=False
    )

    embed.add_field(
        name="⚖️ Sanctions",
        value=(
            "`/demande-sanction` Envoyer une demande de sanction\n"
            "`/sanctions` Consulter le dossier d'un membre"
        ),
        inline=False
    )

    embed.add_field(
        name="🔊 Vocaux",
        value="Rejoins `Créer ta voc` pour créer ton salon personnel.",
        inline=False
    )

    embed.set_footer(text="千月 // Chizuki")

    await interaction.response.send_message(
        embed=embed,
        ephemeral=True
    )

# ==========================================
# COMMANDE PING
# ==========================================

@bot.tree.command(
    name="ping",
    description="Vérifier si Chizuki fonctionne"
)
async def ping(interaction: discord.Interaction):

    latency = round(bot.latency * 1000)

    await interaction.response.send_message(
        f"🖤 Chizuki est en ligne ! Ping : `{latency} ms`"
    )


# ==========================================
# COMMANDE PROFIL
# ==========================================

@bot.tree.command(
    name="profil",
    description="Afficher son profil"
)
async def profil(interaction: discord.Interaction):

    user = interaction.user
    xp, level, messages = get_profile(interaction.guild.id, user.id)

    embed = discord.Embed(
        title=f"Profil de {user.display_name}",
        color=COLOR
    )

    embed.set_thumbnail(url=user.display_avatar.url)

    embed.add_field(
        name="⭐ Niveau",
        value=str(level),
        inline=True
    )

    embed.add_field(
        name="✨ XP",
        value=f"{xp}/{level * 100}",
        inline=True
    )

    embed.add_field(
        name="💬 Messages",
        value=str(messages),
        inline=True
    )

    embed.set_footer(text="千月 // Chizuki")

    await interaction.response.send_message(embed=embed)


# ==========================================
# LEADERBOARD
# ==========================================

@bot.tree.command(
    name="leaderboard",
    description="Afficher le classement des membres"
)
async def leaderboard(interaction: discord.Interaction):

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée sur le serveur.",
            ephemeral=True
        )

    cursor.execute("""
        SELECT user_id, level, xp
        FROM profiles
        WHERE guild_id = ?
        ORDER BY level DESC, xp DESC
        LIMIT 10
    """, (interaction.guild.id,))

    results = cursor.fetchall()

    embed = discord.Embed(
        title="🏆 Classement de Chizuki",
        color=COLOR
    )

    if not results:
        embed.description = "Aucun membre classé pour le moment."

    else:
        lines = []

        for position, (user_id, level, xp) in enumerate(results, start=1):

            member = interaction.guild.get_member(user_id)

            name = (
                member.display_name
                if member
                else f"Utilisateur {user_id}"
            )

            lines.append(
                f"**{position}.** {name} | Niveau {level} | {xp} XP"
            )

        embed.description = "\n".join(lines)

    await interaction.response.send_message(embed=embed)


# ==========================================
# COMMANDE ADMIN : AJOUTER XP
# ==========================================

@bot.tree.command(
    name="addxp",
    description="Ajouter de l'XP à un membre"
)
@app_commands.checks.has_permissions(administrator=True)
async def addxp(
    interaction: discord.Interaction,
    membre: discord.Member,
    montant: app_commands.Range[int, 1, 100000]
):

    xp, level, messages = get_profile(interaction.guild.id, membre.id)

    xp += montant

    while xp >= level * 100:
        xp -= level * 100
        level += 1

    cursor.execute("""
        UPDATE profiles
        SET xp = ?, level = ?
        WHERE guild_id = ? AND user_id = ?
    """, (xp, level, interaction.guild.id, membre.id))

    db.commit()

    await interaction.response.send_message(
        f"✨ {montant} XP ajoutés à {membre.mention} !"
    )


@addxp.error
async def addxp_error(interaction, error):

    if isinstance(error, app_commands.MissingPermissions):
        message = "❌ Tu n'as pas la permission d'utiliser cette commande."

    else:
        message = "Une erreur est survenue."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(
            message,
            ephemeral=True
        )


# ==========================================
# MODALES DES VOCAUX
# ==========================================

class RenameModal(discord.ui.Modal, title="Renommer ton vocal"):

    new_name = discord.ui.TextInput(
        label="Nouveau nom",
        placeholder="Mon salon vocal",
        max_length=90
    )

    async def on_submit(self, interaction):

        channel = interaction.channel

        if temp_channels.get(channel.id) != interaction.user.id:
            return await interaction.response.send_message(
                "Tu n'es pas propriétaire de ce vocal.",
                ephemeral=True
            )

        await channel.edit(name=self.new_name.value)

        await interaction.response.send_message(
            "✏️ Nom du vocal modifié !",
            ephemeral=True
        )


class LimitModal(discord.ui.Modal, title="Modifier la limite"):

    limit = discord.ui.TextInput(
        label="Nombre de membres (0 = illimité)",
        placeholder="0",
        max_length=2
    )

    async def on_submit(self, interaction):

        channel = interaction.channel

        if temp_channels.get(channel.id) != interaction.user.id:
            return await interaction.response.send_message(
                "Tu n'es pas propriétaire de ce vocal.",
                ephemeral=True
            )

        try:
            number = int(self.limit.value)

            if number < 0 or number > 99:
                raise ValueError

        except ValueError:
            return await interaction.response.send_message(
                "Entre un nombre entre 0 et 99.",
                ephemeral=True
            )

        await channel.edit(user_limit=number)

        await interaction.response.send_message(
            f"👥 Limite modifiée : {'illimitée' if number == 0 else number}",
            ephemeral=True
        )


class MemberActionModal(discord.ui.Modal):

    member_id = discord.ui.TextInput(
        label="Identifiant Discord du membre",
        placeholder="123456789012345678",
        max_length=20
    )

    def __init__(self, action):
        super().__init__(title="Gestion des membres")
        self.action = action

    async def on_submit(self, interaction):

        channel = interaction.channel

        if temp_channels.get(channel.id) != interaction.user.id:
            return await interaction.response.send_message(
                "Tu n'es pas propriétaire de ce vocal.",
                ephemeral=True
            )

        try:
            target_id = int(self.member_id.value)
            member = interaction.guild.get_member(target_id)

            if member is None:
                member = await interaction.guild.fetch_member(target_id)

        except (ValueError, discord.NotFound):
            return await interaction.response.send_message(
                "Membre introuvable. Vérifie son identifiant.",
                ephemeral=True
            )

        if member.id == interaction.user.id:
            return await interaction.response.send_message(
                "Tu ne peux pas effectuer cette action sur toi-même.",
                ephemeral=True
            )

        if self.action == "expel":

            if member.voice and member.voice.channel == channel:
                await member.move_to(None)
                message = "👢 Membre expulsé du vocal."
            else:
                message = "Ce membre n'est pas dans ton vocal."

        elif self.action == "ban":

            overwrite = channel.overwrites_for(member)
            overwrite.connect = False

            await channel.set_permissions(
                member,
                overwrite=overwrite
            )

            if member.voice and member.voice.channel == channel:
                await member.move_to(None)

            message = "🔨 Membre bloqué dans ton vocal."

        else:

            overwrite = channel.overwrites_for(member)
            overwrite.connect = None

            if overwrite.is_empty():
                await channel.set_permissions(member, overwrite=None)
            else:
                await channel.set_permissions(
                    member,
                    overwrite=overwrite
                )

            message = "🔓 Blocage retiré."

        await interaction.response.send_message(
            message,
            ephemeral=True
        )


# ==========================================
# PANNEAU DE GESTION DES VOCAUX
# ==========================================

class VoicePanel(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    async def owner_check(self, interaction):

        owner_id = temp_channels.get(interaction.channel.id)

        if owner_id != interaction.user.id:
            await interaction.response.send_message(
                "❌ Seul le propriétaire peut utiliser ce panneau.",
                ephemeral=True
            )
            return False

        return True

    @discord.ui.button(
        label="Renommer",
        emoji="✏️",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:rename"
    )
    async def rename(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(RenameModal())

    @discord.ui.button(
        label="Limite",
        emoji="👥",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:limit"
    )
    async def limit(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(LimitModal())

    @discord.ui.button(
        label="Expulser",
        emoji="👢",
        style=discord.ButtonStyle.danger,
        custom_id="chizuki:expel"
    )
    async def expel(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(
                MemberActionModal("expel")
            )

    @discord.ui.button(
        label="Bannir",
        emoji="🔨",
        style=discord.ButtonStyle.danger,
        custom_id="chizuki:ban"
    )
    async def ban(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(
                MemberActionModal("ban")
            )

    @discord.ui.button(
        label="Débannir",
        emoji="🔓",
        style=discord.ButtonStyle.success,
        custom_id="chizuki:unban"
    )
    async def unban(self, interaction, button):

        if await self.owner_check(interaction):
            await interaction.response.send_modal(
                MemberActionModal("unban")
            )

    @discord.ui.button(
        label="Verrouiller",
        emoji="🔒",
        style=discord.ButtonStyle.secondary,
        custom_id="chizuki:lock"
    )
    async def lock(self, interaction, button):

        if not await self.owner_check(interaction):
            return

        channel = interaction.channel
        everyone = interaction.guild.default_role

        overwrite = channel.overwrites_for(everyone)
        overwrite.connect = False

        await channel.set_permissions(
            everyone,
            overwrite=overwrite
        )

        owner = interaction.user
        owner_overwrite = channel.overwrites_for(owner)
        owner_overwrite.connect = True

        await channel.set_permissions(
            owner,
            overwrite=owner_overwrite
        )

        await interaction.response.send_message(
            "🔒 Vocal verrouillé !",
            ephemeral=True
        )

    @discord.ui.button(
        label="Déverrouiller",
        emoji="🔓",
        style=discord.ButtonStyle.success,
        custom_id="chizuki:unlock"
    )
    async def unlock(self, interaction, button):

        if not await self.owner_check(interaction):
            return

        channel = interaction.channel
        everyone = interaction.guild.default_role

        overwrite = channel.overwrites_for(everyone)
        overwrite.connect = None

        if overwrite.is_empty():
            await channel.set_permissions(everyone, overwrite=None)
        else:
            await channel.set_permissions(
                everyone,
                overwrite=overwrite
            )

        owner_overwrite = channel.overwrites_for(interaction.user)
        owner_overwrite.connect = None

        if owner_overwrite.is_empty():
            await channel.set_permissions(
                interaction.user,
                overwrite=None
            )
        else:
            await channel.set_permissions(
                interaction.user,
                overwrite=owner_overwrite
            )

        await interaction.response.send_message(
            "🔓 Vocal déverrouillé !",
            ephemeral=True
        )


# ==========================================
# CREATION AUTOMATIQUE DES VOCAUX + AFK
# ==========================================

async def move_to_afk(member):
    current_task = asyncio.current_task()

    try:
        await asyncio.sleep(AFK_MUTE_DELAY)

        # Vérifie que le membre est toujours dans un vocal
        # et qu'il est toujours en mute personnel.
        afk_channel_id = get_guild_config(member.guild.id).get("afk_channel_id")
        if (
            afk_channel_id is None
            or not member.voice
            or member.voice.channel is None
            or not member.voice.self_mute
        ):
            return

        # Ne pas déplacer quelqu'un déjà dans le salon AFK.
        if member.voice.channel.id == afk_channel_id:
            return

        afk_channel = member.guild.get_channel(afk_channel_id)

        if not isinstance(afk_channel, discord.VoiceChannel):
            print("Erreur : salon AFK introuvable.")
            return

        # Retire le timer avant le déplacement.
        if mute_tasks.get((member.guild.id, member.id)) is current_task:
            mute_tasks.pop((member.guild.id, member.id), None)

        await member.move_to(
            afk_channel,
            reason="Mute personnel depuis plus de 10 minutes"
        )

        print(f"{member} déplacé dans le salon AFK.")

    except asyncio.CancelledError:
        pass

    except discord.Forbidden:
        print("Chizuki n'a pas la permission de déplacer ce membre.")

    except discord.HTTPException as error:
        print(f"Erreur AFK : {error}")

    finally:
        if mute_tasks.get((member.guild.id, member.id)) is current_task:
            mute_tasks.pop((member.guild.id, member.id), None)


@bot.event
async def on_voice_state_update(member, before, after):

    print(
        f"[VOICE EVENT] {member} | "
        f"Avant : {before.channel} | "
        f"Après : {after.channel}"
    )

    if member.bot:
        return

    # ==========================================
    # SYSTEME AFK : MUTE PERSONNEL 10 MINUTES
    # ==========================================

    # Si le membre change de vocal ou désactive son mute,
    # on annule son ancien compte à rebours.
    if before.channel != after.channel or not after.self_mute:

        old_task = mute_tasks.pop((member.guild.id, member.id), None)

        if old_task:
            old_task.cancel()

    # Si le membre est toujours mute personnellement,
    # on démarre un nouveau compte à rebours.
    if (
        after.channel
        and after.self_mute
        and get_guild_config(member.guild.id).get("afk_channel_id") is not None
        and after.channel.id != get_guild_config(member.guild.id).get("afk_channel_id")
        and (member.guild.id, member.id) not in mute_tasks
    ):
        mute_tasks[(member.guild.id, member.id)] = asyncio.create_task(
            move_to_afk(member)
        )

        print(f"Compte à rebours AFK lancé pour {member}.")

    # ==========================================
    # CREATION AUTOMATIQUE DES VOCAUX
    # ==========================================

    # Le membre rejoint le salon de création
    guild_config = get_guild_config(member.guild.id)
    temp_voice_channel_id = guild_config.get("temp_voice_channel_id")
    temp_category_id = guild_config.get("temp_category_id")
    if after.channel and temp_voice_channel_id and after.channel.id == temp_voice_channel_id:

        category = member.guild.get_channel(temp_category_id) if temp_category_id else None

        if not isinstance(category, discord.CategoryChannel):
            print("Erreur : catégorie des vocaux introuvable.")
            return

        channel = None

        try:
            channel = await member.guild.create_voice_channel(
                name=f"🔊・Vocal de {member.display_name}",
                category=category,
                user_limit=0
            )

            temp_channels[channel.id] = member.id

            cursor.execute("""
                INSERT OR REPLACE INTO temp_voice_channels
                (channel_id, owner_id, guild_id)
                VALUES (?, ?, ?)
            """, (channel.id, member.id, member.guild.id))

            db.commit()

            await member.move_to(channel)

            embed = discord.Embed(
                title="千月 // CHIZUKI",
                description=(
                    f"Bienvenue dans ton vocal personnel, {member.mention} !\n\n"
                    "Utilise les boutons ci-dessous pour gérer ton salon.\n\n"
                    "✏️ Renommer\n"
                    "👥 Modifier la limite\n"
                    "👢 Expulser un membre\n"
                    "🔨 Bannir un membre\n"
                    "🔓 Débannir un membre\n"
                    "🔒 Verrouiller / déverrouiller"
                ),
                color=COLOR
            )

            embed.set_footer(
                text="Chizuki • Vocaux temporaires"
            )

            await channel.send(
                embed=embed,
                view=VoicePanel()
            )

            print(f"Vocal créé : {channel.name}")

        except discord.Forbidden:
            print("Chizuki n'a pas les permissions nécessaires.")

            if channel:
                temp_channels.pop(channel.id, None)

                cursor.execute(
                    "DELETE FROM temp_voice_channels WHERE channel_id = ?",
                    (channel.id,)
                )
                db.commit()

                await channel.delete()

        except discord.HTTPException as error:
            print(f"Erreur de création du vocal : {error}")

            if channel:
                temp_channels.pop(channel.id, None)

                cursor.execute(
                    "DELETE FROM temp_voice_channels WHERE channel_id = ?",
                    (channel.id,)
                )
                db.commit()

                await channel.delete()

    # ==========================================
    # SUPPRESSION DES VOCAUX VIDES
    # ==========================================

    if before.channel and before.channel.id in temp_channels:

        old_channel = before.channel

        if len(old_channel.members) == 0:

            temp_channels.pop(old_channel.id, None)

            cursor.execute(
                "DELETE FROM temp_voice_channels WHERE channel_id = ?",
                (old_channel.id,)
            )

            db.commit()

            try:
                await old_channel.delete(
                    reason="Vocal temporaire vide"
                )

                print(f"Vocal supprimé : {old_channel.name}")

            except discord.NotFound:
                pass

            except discord.Forbidden:
                print("Impossible de supprimer le vocal.")

# ==========================================
# ARRIVÉES ET DÉPARTS
# ==========================================

@bot.event
async def on_member_join(member):

    channel = member.guild.get_channel(get_guild_config(member.guild.id).get("arrival_channel_id"))

    if channel is None:
        return

    embed = discord.Embed(
        title="🌸 Bienvenue sur Chizuki !",
        description=(
            f"Bienvenue {member.mention} ! 💗\n\n"
            "Nous sommes ravis de t'accueillir parmi nous !"
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)
    embed.set_footer(
        text=f"Nous sommes maintenant {member.guild.member_count} membres !"
    )

    await channel.send(embed=embed)


@bot.event
async def on_member_remove(member):

    channel = member.guild.get_channel(get_guild_config(member.guild.id).get("departure_channel_id"))

    if channel is None:
        return

    embed = discord.Embed(
        title="🍂 Un membre nous quitte...",
        description=(
            f"**{member.name}** vient de quitter le serveur.\n\n"
            "Nous espérons te revoir bientôt ! 💗"
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)

    await channel.send(embed=embed)

# =====================================================
# 千月 // CHIZUKI
# SYSTEME DE SANCTIONS ET DEMANDES
# =====================================================

# ---------- CONFIGURATION ----------

# Les rôles et salons de sanctions sont stockés dans guild_config,
# séparément pour chaque serveur.


# ---------- BASE DE DONNEES ----------

cursor.execute("""
CREATE TABLE IF NOT EXISTS sanction_requests (
    request_id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    requester_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    sanction_type TEXT NOT NULL,
    duration INTEGER DEFAULT 0,
    reason TEXT NOT NULL,
    status TEXT DEFAULT 'pending',
    message_id INTEGER,
    reviewer_id INTEGER,
    created_at INTEGER NOT NULL,
    processed_at INTEGER
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS sanctions (
    sanction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    sanction_type TEXT NOT NULL,
    duration INTEGER DEFAULT 0,
    reason TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    active INTEGER DEFAULT 1
)
""")

# Migration douce : mémorise l'administrateur ayant modifié une demande.
try:
    cursor.execute("ALTER TABLE sanction_requests ADD COLUMN edited_by INTEGER")
except sqlite3.OperationalError:
    pass  # La colonne existe déjà.

# Date d'expiration des bans temporaires (migration compatible avec l'ancienne base).
try:
    cursor.execute("ALTER TABLE sanctions ADD COLUMN expires_at INTEGER DEFAULT 0")
except sqlite3.OperationalError:
    pass

cursor.execute("""
CREATE TABLE IF NOT EXISTS sanction_notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    author_id INTEGER NOT NULL,
    note TEXT NOT NULL,
    created_at INTEGER NOT NULL
)
""")

db.commit()


# ---------- PERMISSIONS ----------

def has_staff_access(member):
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator or member.id == member.guild.owner_id:
        return True
    allowed = get_configured_roles(member.guild.id, "staff_role_ids")
    return any(role.id in allowed for role in member.roles)


def is_administrator(member):
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator or member.id == member.guild.owner_id:
        return True
    allowed = get_configured_roles(member.guild.id, "reviewer_role_ids")
    return any(role.id in allowed for role in member.roles)


# ---------- OUTILS ----------

def sanction_name(sanction_type):

    names = {
        "warn": "Avertissement",
        "timeout": "Mute / Timeout",
        "kick": "Expulsion",
        "ban": "Bannissement"
    }

    return names.get(sanction_type, sanction_type)


def format_duration(minutes):

    if minutes <= 0:
        return "Aucune"

    if minutes < 60:
        return f"{minutes} minute(s)"

    if minutes < 1440:
        return f"{minutes // 60} heure(s)"

    return f"{minutes // 1440} jour(s)"


def format_sanction_duration(sanction_type, minutes):
    if sanction_type == "ban" and minutes == 0:
        return "Définitif"
    return format_duration(minutes)


def parse_timeout_duration(value):
    """Accepte uniquement les heures (h) ou les jours (j), retourne des minutes."""
    value = value.strip().lower().replace(" ", "")
    match = re.fullmatch(r"([1-9][0-9]*)(h|j)", value)
    if match is None:
        raise ValueError("Pour un mute, indique une durée en heures ou jours : 2h, 12h, 1j ou 7j.")

    amount = int(match.group(1))
    unit = match.group(2)
    minutes = amount * (60 if unit == "h" else 1440)

    if minutes > 40320:
        raise ValueError("Un mute ne peut pas dépasser 28 jours (28j).")
    return minutes


def format_timeout_input(minutes):
    """Formate une ancienne durée enregistrée en minutes pour le champ h/j."""
    if not minutes or minutes <= 0:
        return ""
    if minutes % 1440 == 0:
        return f"{minutes // 1440}j"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return ""


def parse_ban_duration(value):
    """Convertit 10min, 1j, 1sem ou vide en minutes. Vide = permanent."""
    value = value.strip().lower().replace(" ", "")
    if value == "":
        return 0
    if value.endswith("min"):
        amount = int(value[:-3])
        minutes = amount
    elif value.endswith("sem"):
        amount = int(value[:-3])
        minutes = amount * 7 * 24 * 60
    elif value.endswith("j"):
        amount = int(value[:-1])
        minutes = amount * 24 * 60
    else:
        raise ValueError("Utilise 10min, 1j, 1sem ou laisse vide pour un ban définitif.")
    if minutes <= 0 or minutes > 525600:
        raise ValueError("La durée doit être positive et ne pas dépasser 365 jours.")
    return minutes


async def send_sanction_log(guild, embed):

    channel = guild.get_channel(get_guild_config(guild.id).get("sanction_channel_id"))

    if channel is None:
        print("[SANCTIONS] Salon de logs introuvable.")
        return

    try:
        await channel.send(embed=embed)

    except discord.HTTPException as error:
        print(f"[SANCTIONS] Erreur de journalisation : {error}")



# =====================================================
# CREATION CENTRALISEE D'UNE DEMANDE
# =====================================================

async def create_sanction_request(
    guild,
    requester,
    member,
    sanction_type,
    duration,
    reason
):
    """Crée une demande en attente sans appliquer la sanction."""

    request_channel = guild.get_channel(get_guild_config(guild.id).get("sanction_request_channel_id"))

    if not isinstance(request_channel, discord.TextChannel):
        return None, "Salon des demandes introuvable."

    now = int(datetime.datetime.now().timestamp())

    # Enregistrement dans la base de données.
    cursor.execute("""
        INSERT INTO sanction_requests (
            guild_id,
            requester_id,
            member_id,
            sanction_type,
            duration,
            reason,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        guild.id,
        requester.id,
        member.id,
        sanction_type,
        duration,
        reason.strip(),
        now
    ))

    request_id = cursor.lastrowid
    db.commit()

    # -------------------------------------------------
    # EMBED PRINCIPAL
    # -------------------------------------------------

    embed = discord.Embed(
        title=f"🔨 Demande de sanction · #{request_id}",
        description=(
            "Une demande attend la décision d'un administrateur.\n"
            "Aucune sanction ne sera appliquée avant validation."
        ),
        color=COLOR
    )

    embed.add_field(
        name="Demandeur",
        value=requester.mention,
        inline=True
    )

    embed.add_field(
        name="Membre",
        value=f"{member.mention} (`{member.id}`)",
        inline=True
    )

    embed.set_thumbnail(url=member.display_avatar.url)

    embed.add_field(
        name="Sanction demandée",
        value=sanction_name(sanction_type),
        inline=True
    )

    embed.add_field(
        name="Durée",
        value=format_sanction_duration(sanction_type, duration),
        inline=True
    )

    embed.add_field(
        name="Raison",
        value=reason.strip(),
        inline=False
    )

    embed.add_field(
        name="Demandée le",
        value=f"<t:{now}:F>",
        inline=False
    )

    embed.set_footer(
        text=f"Demande #{request_id} • En attente de validation"
    )

    # -------------------------------------------------
    # EMBED DE LA BANNIÈRE
    # -------------------------------------------------

    banner_embed = discord.Embed(
        color=COLOR
    )

    banner_embed.set_image(
        url=SANCTION_BANNER_URL
    )

    # -------------------------------------------------
    # ENVOI DU MESSAGE UNIQUE
    # -------------------------------------------------

    try:

        message = await request_channel.send(
            content=" ".join(f"<@&{role_id}>" for role_id in sorted(get_configured_roles(guild.id, "reviewer_role_ids"))),
            embeds=[
                banner_embed,
                embed
            ],
            view=SanctionReviewView(),
            allowed_mentions=discord.AllowedMentions(
                roles=True,
                users=False,
                everyone=False
            )
        )

    except discord.HTTPException as error:

        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'failed'
            WHERE request_id = ?
        """, (request_id,))

        db.commit()

        print(
            f"[SANCTIONS] Impossible de publier "
            f"la demande #{request_id} : {error}"
        )

        return None, "Impossible d'envoyer la demande dans le salon prévu."

    # -------------------------------------------------
    # SAUVEGARDE DE L'ID DU MESSAGE
    # -------------------------------------------------

    cursor.execute("""
        UPDATE sanction_requests
        SET message_id = ?
        WHERE request_id = ?
    """, (
        message.id,
        request_id
    ))

    db.commit()

    return request_id, None

# =====================================================
# MODIFICATION D'UNE DEMANDE EN ATTENTE
# =====================================================

class SanctionEditModal(discord.ui.Modal):

    def __init__(self, request_id, message_id, channel_id,
                 sanction_type, duration, reason):
        super().__init__(title=f"Modifier la demande #{request_id}")
        self.request_id = request_id
        self.message_id = message_id
        self.channel_id = channel_id

        self.sanction_field = discord.ui.TextInput(
            label="Type : warn, timeout, kick ou ban",
            placeholder="warn / timeout / kick / ban",
            default=sanction_type,
            max_length=20,
            required=True
        )
        self.duration_field = discord.ui.TextInput(
            label="Durée du ban ou du mute",
            placeholder="Mute : 2h ou 7j | Ban : 10min, 1j, 1sem ou vide",
            default=("" if sanction_type == "ban" and duration == 0 else (f"{duration}min" if sanction_type == "ban" else format_timeout_input(duration))),
            max_length=10,
            required=(sanction_type != "ban")
        )
        self.reason_field = discord.ui.TextInput(
            label="Motif de la sanction",
            default=reason,
            style=discord.TextStyle.paragraph,
            max_length=400,
            required=True
        )

        self.add_item(self.sanction_field)
        self.add_item(self.duration_field)
        self.add_item(self.reason_field)

    async def on_submit(self, interaction: discord.Interaction):

        if interaction.guild is None or not is_administrator(interaction.user):
            return await interaction.response.send_message(
                "❌ Seuls les administrateurs peuvent modifier une demande.",
                ephemeral=True
            )

        aliases = {
            "warn": "warn",
            "avertissement": "warn",
            "timeout": "timeout",
            "mute": "timeout",
            "kick": "kick",
            "expulsion": "kick",
            "ban": "ban",
            "bannissement": "ban"
        }
        raw_type = self.sanction_field.value.strip().lower()
        sanction_type = aliases.get(raw_type)

        if sanction_type is None:
            return await interaction.response.send_message(
                "❌ Type invalide. Utilise warn, timeout, kick ou ban.",
                ephemeral=True
            )

        try:
            if sanction_type == "ban":
                duration = parse_ban_duration(self.duration_field.value)
            elif sanction_type == "timeout":
                duration = parse_timeout_duration(self.duration_field.value)
            else:
                duration = 0
        except ValueError as error:
            return await interaction.response.send_message(
                f"❌ {error}", ephemeral=True
            )

        reason = self.reason_field.value.strip()
        if not reason:
            return await interaction.response.send_message(
                "❌ Le motif ne peut pas être vide.",
                ephemeral=True
            )

        if sanction_type == "timeout":
            if duration < 1 or duration > 40320:
                return await interaction.response.send_message(
                    "❌ Un mute doit durer entre 1h et 28j. Utilise par exemple 2h ou 7j.",
                    ephemeral=True
                )
        elif sanction_type != "ban":
            duration = 0

        cursor.execute("""
            UPDATE sanction_requests
            SET sanction_type = ?, duration = ?, reason = ?, edited_by = ?
            WHERE request_id = ? AND guild_id = ? AND status = 'pending'
        """, (
            sanction_type,
            duration,
            reason,
            interaction.user.id,
            self.request_id,
            interaction.guild.id
        ))
        db.commit()

        if cursor.rowcount != 1:
            return await interaction.response.send_message(
                "❌ Cette demande n'est plus en attente ou a déjà été traitée.",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)

        channel = interaction.guild.get_channel(self.channel_id)
        if channel is None:
            try:
                channel = await interaction.guild.fetch_channel(self.channel_id)
            except discord.HTTPException:
                channel = None

        if channel is None:
            return await interaction.followup.send(
                "La demande a été modifiée dans la base, mais son message est introuvable.",
                ephemeral=True
            )

        try:
            request_message = await channel.fetch_message(self.message_id)
        except discord.HTTPException:
            return await interaction.followup.send(
                "La demande a été modifiée, mais son message Discord est introuvable.",
                ephemeral=True
            )

        cursor.execute("""
            SELECT requester_id, member_id, created_at
            FROM sanction_requests
            WHERE request_id = ?
        """, (self.request_id,))
        row = cursor.fetchone()
        if row is None:
            return await interaction.followup.send(
                "Demande introuvable après modification.",
                ephemeral=True
            )

        requester_id, member_id, created_at = row
        embed = discord.Embed(
            title=f"🔨 Demande de sanction · #{self.request_id}",
            description="Demande modifiée. Elle attend toujours la validation d'un administrateur.",
            color=COLOR
        )
        embed.add_field(name="Demandeur", value=f"<@{requester_id}>", inline=True)
        embed.add_field(name="Membre", value=f"<@{member_id}> (`{member_id}`)", inline=True)
        edited_member = interaction.guild.get_member(member_id)
        if edited_member is not None:
            embed.set_thumbnail(url=edited_member.display_avatar.url)
        embed.add_field(name="Sanction demandée", value=sanction_name(sanction_type), inline=True)
        embed.add_field(name="Durée", value=format_sanction_duration(sanction_type, duration), inline=True)
        embed.add_field(name="Raison", value=reason, inline=False)
        embed.add_field(name="Demandée le", value=f"<t:{created_at}:F>", inline=True)
        embed.add_field(name="Modifiée par", value=interaction.user.mention, inline=True)
        embed.set_footer(text=f"Demande #{self.request_id} • En attente de validation")

       
        # La bannière reste au-dessus de la fiche après modification.
        existing_embeds = request_message.embeds

        if len(existing_embeds) >= 2:
            await request_message.edit(
                embeds=[existing_embeds[0], embed],
                view=SanctionReviewView()
            )
        else:
            await request_message.edit(
                embed=embed,
                view=SanctionReviewView()
            )

        await interaction.followup.send(
            "✅ Demande modifiée. Elle n'a pas encore été appliquée : clique sur Valider pour l'exécuter.",
            ephemeral=True
        )


# =====================================================
# VALIDATION DES DEMANDES
# =====================================================

class SanctionReviewView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)

    # -------------------------------------------------
    # CONSERVATION DE LA BANNIÈRE
    # -------------------------------------------------

    async def update_request_message(self, interaction, embed, view=None):
        """
        Conserve la première embed (bannière) et remplace
        uniquement la fiche de demande.
        """
        existing_embeds = interaction.message.embeds

        if len(existing_embeds) >= 2:
            banner_embed = existing_embeds[0]

            await interaction.message.edit(
                embeds=[banner_embed, embed],
                view=view
            )
        else:
            await interaction.message.edit(
                embed=embed,
                view=view
            )

    # -------------------------------------------------
    # RÉCUPÉRATION DE LA DEMANDE
    # -------------------------------------------------

    async def get_pending_request(self, interaction):

        if interaction.guild is None:
            await interaction.response.send_message(
                "Cette action doit être effectuée sur le serveur.",
                ephemeral=True
            )
            return None

        if not is_administrator(interaction.user):
            await interaction.response.send_message(
                "❌ Seuls les administrateurs Discord peuvent valider, refuser ou modifier une demande.",
                ephemeral=True
            )
            return None

        cursor.execute("""
            SELECT request_id, requester_id, member_id,
                   sanction_type, duration, reason, status, created_at
            FROM sanction_requests
            WHERE message_id = ? AND guild_id = ?
        """, (interaction.message.id, interaction.guild.id))

        request = cursor.fetchone()

        if request is None:
            await interaction.response.send_message(
                "❌ Demande introuvable.",
                ephemeral=True
            )
            return None

        if request[6] != "pending":
            await interaction.response.send_message(
                "Cette demande a déjà été traitée.",
                ephemeral=True
            )
            return None

        return request

    # -------------------------------------------------
    # BOUTON : VALIDER
    # -------------------------------------------------

    @discord.ui.button(
        label="Valider",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="chizuki:sanction_accept"
    )
    async def accept(self, interaction: discord.Interaction, button):
        await self.process_request(interaction, True)

    # -------------------------------------------------
    # BOUTON : REFUSER
    # -------------------------------------------------

    @discord.ui.button(
        label="Refuser",
        emoji="❌",
        style=discord.ButtonStyle.danger,
        custom_id="chizuki:sanction_refuse"
    )
    async def refuse(self, interaction: discord.Interaction, button):
        await self.process_request(interaction, False)

    # -------------------------------------------------
    # BOUTON : MODIFIER
    # -------------------------------------------------

    @discord.ui.button(
        label="Modifier",
        emoji="✏️",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:sanction_edit"
    )
    async def edit_request(self, interaction: discord.Interaction, button):

        request = await self.get_pending_request(interaction)

        if request is None:
            return

        request_id = request[0]
        sanction_type = request[3]
        duration = request[4]
        reason = request[5]

        await interaction.response.send_modal(
            SanctionEditModal(
                request_id=request_id,
                message_id=interaction.message.id,
                channel_id=interaction.channel_id,
                sanction_type=sanction_type,
                duration=duration,
                reason=reason
            )
        )

    # -------------------------------------------------
    # TRAITEMENT : VALIDATION OU REFUS
    # -------------------------------------------------

    async def process_request(self, interaction, accepted):

        request = await self.get_pending_request(interaction)

        if request is None:
            return

        (
            request_id,
            requester_id,
            member_id,
            sanction_type,
            duration,
            reason,
            status,
            created_at
        ) = request

        now = int(datetime.datetime.now().timestamp())

        # =================================================
        # REFUS DE LA DEMANDE
        # =================================================

        if not accepted:

            cursor.execute("""
                UPDATE sanction_requests
                SET status = 'refused',
                    reviewer_id = ?,
                    processed_at = ?
                WHERE request_id = ?
                AND status = 'pending'
            """, (
                interaction.user.id,
                now,
                request_id
            ))

            db.commit()

            if cursor.rowcount != 1:
                return await interaction.response.send_message(
                    "Cette demande est déjà en cours de traitement.",
                    ephemeral=True
                )

            await interaction.response.defer(ephemeral=True)

            embed = discord.Embed(
                title=f"❌ Demande de sanction · #{request_id}",
                description=(
                    "Cette demande a été refusée.\n"
                    "Aucune sanction n'a été appliquée."
                ),
                color=discord.Color.red()
            )

            embed.add_field(
                name="Demandeur",
                value=f"<@{requester_id}>",
                inline=True
            )

            embed.add_field(
                name="Administrateur",
                value=interaction.user.mention,
                inline=True
            )

            embed.add_field(
                name="Membre concerné",
                value=f"<@{member_id}>",
                inline=False
            )

            embed.add_field(
                name="Sanction demandée",
                value=sanction_name(sanction_type),
                inline=True
            )

            embed.add_field(
                name="Motif",
                value=reason,
                inline=False
            )

            embed.set_footer(
                text=f"Demande #{request_id} • Refusée"
            )

            await send_sanction_log(
                interaction.guild,
                embed
            )

            # Conserve la bannière d'origine.
            await self.update_request_message(
                interaction,
                embed,
                view=None
            )

            return await interaction.followup.send(
                "❌ Demande refusée. Aucune sanction n'a été appliquée.",
                ephemeral=True
            )

        # =================================================
        # VERROUILLAGE DE LA DEMANDE
        # =================================================

        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'processing'
            WHERE request_id = ?
            AND status = 'pending'
        """, (request_id,))

        db.commit()

        if cursor.rowcount != 1:
            return await interaction.response.send_message(
                "Cette demande est déjà en cours de traitement.",
                ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)

        # =================================================
        # APPLICATION DE LA SANCTION
        # =================================================

        try:

            member = interaction.guild.get_member(member_id)

            if member is None:
                member = await interaction.guild.fetch_member(member_id)

            if member.id == interaction.guild.owner_id or member.bot:
                raise ValueError(
                    "Ce membre ne peut pas être sanctionné par ce système."
                )

            if sanction_type == "warn":

                # L'avertissement est enregistré dans l'historique.
                pass

            elif sanction_type == "timeout":

                if duration <= 0:
                    raise ValueError(
                        "Durée du timeout invalide."
                    )

                await member.timeout(
                    datetime.timedelta(minutes=duration),
                    reason=reason
                )

            elif sanction_type == "kick":

                await member.kick(
                    reason=reason
                )

            elif sanction_type == "ban":

                await interaction.guild.ban(
                    member,
                    reason=reason,
                    delete_message_seconds=0
                )

            else:
                raise ValueError(
                    "Type de sanction inconnu."
                )

        except Exception as error:

            cursor.execute("""
                UPDATE sanction_requests
                SET status = 'failed',
                    reviewer_id = ?,
                    processed_at = ?
                WHERE request_id = ?
                AND status = 'processing'
            """, (
                interaction.user.id,
                int(datetime.datetime.now().timestamp()),
                request_id
            ))

            db.commit()

            print(
                f"[SANCTIONS] Échec de validation #{request_id} : {error}"
            )

            failed_embed = discord.Embed(
                title=f"⚠️ Échec de la sanction · Demande #{request_id}",
                description=(
                    "L'administrateur a validé la demande, mais Discord "
                    "n'a pas permis d'appliquer la sanction.\n\n"
                    "Vérifie les permissions du bot et la hiérarchie des rôles."
                ),
                color=discord.Color.orange()
            )

            failed_embed.add_field(
                name="Membre",
                value=f"<@{member_id}>",
                inline=False
            )

            failed_embed.add_field(
                name="Sanction",
                value=sanction_name(sanction_type),
                inline=True
            )

            failed_embed.add_field(
                name="Motif",
                value=reason,
                inline=False
            )

            failed_embed.set_footer(
                text=f"Demande #{request_id} • Échec"
            )

            # Conserve la bannière d'origine.
            await self.update_request_message(
                interaction,
                failed_embed,
                view=None
            )

            return await interaction.followup.send(
                "❌ Impossible d'appliquer la sanction. "
                "La demande est marquée comme échouée.",
                ephemeral=True
            )

        # =================================================
        # ENREGISTREMENT DE LA SANCTION
        # =================================================

        now = int(datetime.datetime.now().timestamp())

        expires_at = (
            now + duration * 60
            if sanction_type == "ban" and duration > 0
            else 0
        )

        cursor.execute("""
            INSERT INTO sanctions (
                request_id,
                guild_id,
                member_id,
                moderator_id,
                sanction_type,
                duration,
                reason,
                created_at,
                expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            request_id,
            interaction.guild.id,
            member_id,
            interaction.user.id,
            sanction_type,
            duration,
            reason,
            now,
            expires_at
        ))

        sanction_id = cursor.lastrowid

        cursor.execute("""
            UPDATE sanction_requests
            SET status = 'accepted',
                reviewer_id = ?,
                processed_at = ?
            WHERE request_id = ?
            AND status = 'processing'
        """, (
            interaction.user.id,
            now,
            request_id
        ))

        db.commit()

        # =================================================
        # NOTIFICATION PRIVÉE DU MEMBRE
        # =================================================

        try:

            dm_embed = discord.Embed(
                title="千月 // Notification de sanction",
                description=(
                    f"Une sanction a été appliquée sur "
                    f"**{interaction.guild.name}**."
                ),
                color=COLOR
            )

            dm_embed.add_field(
                name="Sanction",
                value=sanction_name(sanction_type),
                inline=True
            )

            dm_embed.add_field(
                name="Durée",
                value=format_sanction_duration(
                    sanction_type,
                    duration
                ),
                inline=True
            )

            dm_embed.add_field(
                name="Motif",
                value=reason,
                inline=False
            )

            dm_embed.set_footer(
                text=f"Dossier de sanction #{sanction_id}"
            )

            await member.send(
                embed=dm_embed
            )

        except discord.HTTPException:
            print(
                "[SANCTIONS] DM impossible pour ce membre."
            )

        # =================================================
        # STATISTIQUES DU MEMBRE
        # =================================================

        cursor.execute("""
            SELECT COUNT(*)
            FROM sanctions
            WHERE member_id = ?
            AND guild_id = ?
        """, (
            member_id,
            interaction.guild.id
        ))

        total_sanctions = cursor.fetchone()[0]

        cursor.execute("""
            SELECT COUNT(*)
            FROM sanctions
            WHERE member_id = ?
            AND guild_id = ?
            AND sanction_type = 'warn'
            AND active = 1
        """, (
            member_id,
            interaction.guild.id
        ))

        active_warns = cursor.fetchone()[0]

        # =================================================
        # FICHE FINALE DE SANCTION
        # =================================================

        log_embed = discord.Embed(
            title=f"🔨 Demande de sanction · `#{request_id}`",
            description=(
                "✅ **Acceptée**\n\n"
                f"👤 **Demandeur :** <@{requester_id}>\n"
                f"🧑 **Membre :** <@{member_id}> (`{member_id}`)\n"
                f"📚 **Dossier :** {total_sanctions} sanction(s) · "
                f"{active_warns} avertissement(s) actif(s)"
            ),
            color=COLOR
        )

        log_embed.set_thumbnail(
            url=member.display_avatar.url
        )

        log_embed.add_field(
            name="🔨 Sanction demandée",
            value=(
                f"{sanction_name(sanction_type)} · "
                f"**{format_sanction_duration(sanction_type, duration)}**"
            ),
            inline=False
        )

        log_embed.add_field(
            name="📝 Raison",
            value=reason,
            inline=False
        )

        log_embed.add_field(
            name="🕒 Demandée le",
            value=f"<t:{created_at}:F>",
            inline=False
        )

        log_embed.add_field(
            name="✅ Acceptée par",
            value=(
                f"{interaction.user.mention} le <t:{now}:F> "
                f"→ sanction `#{sanction_id}`"
            ),
            inline=False
        )

        log_embed.set_footer(
            text="Demande traitée une seule fois · Journalisée"
        )

        await send_sanction_log(
            interaction.guild,
            log_embed
        )

        # Conserve la bannière d'origine.
        await self.update_request_message(
            interaction,
            log_embed,
            view=None
        )

        await interaction.followup.send(
            f"✅ Sanction appliquée. Dossier #{sanction_id}.",
            ephemeral=True
        )


# =====================================================
# COMMANDE : DEMANDE DE SANCTION
# =====================================================

@bot.tree.command(
    name="demande-sanction",
    description="Créer une demande de sanction pour un membre"
)
@app_commands.choices(sanction=[
    app_commands.Choice(
        name="Avertissement",
        value="warn"
    ),
    app_commands.Choice(
        name="Mute / Timeout",
        value="timeout"
    ),
    app_commands.Choice(
        name="Expulsion",
        value="kick"
    ),
    app_commands.Choice(
        name="Bannissement",
        value="ban"
    )
])
async def demande_sanction(
    interaction: discord.Interaction,
    membre: discord.Member,
    sanction: app_commands.Choice[str],
    raison: str,
    duree_minutes: app_commands.Range[int, 0, 40320] = 0
):

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée sur le serveur.",
            ephemeral=True
        )

    if not has_staff_access(interaction.user):
        return await interaction.response.send_message(
            "❌ Tu n'as pas accès aux demandes de sanctions.",
            ephemeral=True
        )

    if membre.id == interaction.user.id or membre.bot:
        return await interaction.response.send_message(
            "❌ Tu ne peux pas demander cette sanction pour toi-même "
            "ou pour un bot.",
            ephemeral=True
        )

    if not raison.strip() or len(raison) > 400:
        return await interaction.response.send_message(
            "Le motif doit contenir entre 1 et 400 caractères.",
            ephemeral=True
        )

    sanction_type = sanction.value

    if sanction_type == "timeout" and duree_minutes <= 0:
        return await interaction.response.send_message(
            "Un timeout doit avoir une durée supérieure à zéro.",
            ephemeral=True
        )

    if sanction_type != "timeout":
        duree_minutes = 0

    request_id, error = await create_sanction_request(
        interaction.guild,
        interaction.user,
        membre,
        sanction_type,
        duree_minutes,
        raison
    )

    if error:
        return await interaction.response.send_message(
            f"❌ {error}",
            ephemeral=True
        )

    await interaction.response.send_message(
        f"✅ Ta demande **#{request_id}** a été envoyée "
        "dans le salon des demandes. "
        "Aucune sanction ne sera appliquée avant validation administrative.",
        ephemeral=True
    )

# =====================================================
# EXPIRATION AUTOMATIQUE DES BANS TEMPORAIRES
# =====================================================

@tasks.loop(seconds=60)
async def check_temporary_bans():
    now = int(datetime.datetime.now().timestamp())
    cursor.execute("""
        SELECT sanction_id, guild_id, member_id
        FROM sanctions
        WHERE sanction_type = 'ban' AND active = 1
          AND expires_at > 0 AND expires_at <= ?
    """, (now,))
    expired = cursor.fetchall()

    for sanction_id, guild_id, member_id in expired:
        guild = bot.get_guild(guild_id)
        if guild is None:
            continue
        try:
            await guild.unban(
                discord.Object(id=member_id),
                reason=f"Fin automatique du ban temporaire #{sanction_id}"
            )
        except discord.NotFound:
            pass  # Déjà débanni manuellement.
        except discord.HTTPException as error:
            print(f"[SANCTIONS] Échec du débannissement #{sanction_id}: {error}")
            continue

        cursor.execute(
            "UPDATE sanctions SET active = 0 WHERE sanction_id = ?",
            (sanction_id,)
        )
        db.commit()
        print(f"[SANCTIONS] Ban temporaire #{sanction_id} terminé.")


@check_temporary_bans.before_loop
async def before_check_temporary_bans():
    await bot.wait_until_ready()


# =====================================================
# COMMANDE : ANNULER UNE SANCTION
# =====================================================

@bot.tree.command(
    name="annuler-sanction",
    description="Annuler une sanction active à partir de son numéro"
)
@app_commands.describe(sanction_id="Numéro de sanction visible dans le dossier")
async def annuler_sanction(interaction: discord.Interaction, sanction_id: int):
    if interaction.guild is None or not is_administrator(interaction.user):
        return await interaction.response.send_message(
            "❌ Seuls les administrateurs Discord peuvent annuler une sanction.",
            ephemeral=True
        )

    cursor.execute("""
        SELECT member_id, sanction_type, active
        FROM sanctions
        WHERE sanction_id = ? AND guild_id = ?
    """, (sanction_id, interaction.guild.id))
    row = cursor.fetchone()
    if row is None:
        return await interaction.response.send_message("❌ Sanction introuvable.", ephemeral=True)

    member_id, sanction_type, active = row
    if not active:
        return await interaction.response.send_message("Cette sanction est déjà inactive.", ephemeral=True)
    if sanction_type == "kick":
        return await interaction.response.send_message(
            "❌ Un kick ne peut pas être annulé. Le membre peut rejoindre avec une invitation.",
            ephemeral=True
        )

    try:
        if sanction_type == "ban":
            await interaction.guild.unban(
                discord.Object(id=member_id),
                reason=f"Sanction #{sanction_id} annulée par {interaction.user}"
            )
        elif sanction_type == "timeout":
            member = interaction.guild.get_member(member_id)
            if member is None:
                member = await interaction.guild.fetch_member(member_id)
            await member.timeout(None, reason=f"Sanction #{sanction_id} annulée")
        # Un warn n'a pas d'action Discord à retirer : on le marque inactif.
    except discord.NotFound:
        if sanction_type == "ban":
            return await interaction.response.send_message("Ce membre n'est déjà plus banni.", ephemeral=True)
        return await interaction.response.send_message("Membre introuvable sur le serveur.", ephemeral=True)
    except discord.HTTPException as error:
        return await interaction.response.send_message(
            f"❌ Discord a refusé l'annulation : {error}", ephemeral=True
        )

    cursor.execute("UPDATE sanctions SET active = 0 WHERE sanction_id = ?", (sanction_id,))
    db.commit()
    await interaction.response.send_message(
        f"✅ Sanction **#{sanction_id}** annulée. Type : **{sanction_name(sanction_type)}**.",
        ephemeral=True
    )


# =====================================================
# COMMANDE : HISTORIQUE DES SANCTIONS
# =====================================================

@bot.tree.command(
    name="sanctions",
    description="Consulter le dossier de sanctions d'un membre"
)
async def sanctions(
    interaction: discord.Interaction,
    membre: discord.Member
):

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée sur le serveur.",
            ephemeral=True
        )

    if not has_staff_access(interaction.user):
        return await interaction.response.send_message(
            "❌ Tu n'as pas accès aux dossiers de sanctions.",
            ephemeral=True
        )

    cursor.execute("""
        SELECT sanction_id, sanction_type, duration,
               reason, moderator_id, created_at
        FROM sanctions
        WHERE guild_id = ? AND member_id = ?
        ORDER BY sanction_id DESC
        LIMIT 10
    """, (
        interaction.guild.id,
        membre.id
    ))

    results = cursor.fetchall()

    embed = discord.Embed(
        title="千月 // DOSSIER DE SANCTIONS",
        description=(
            f"Membre : {membre.mention}\n"
            f"Identifiant : `{membre.id}`"
        ),
        color=COLOR
    )

    if not results:

        embed.add_field(
            name="Historique",
            value="Aucune sanction enregistrée.",
            inline=False
        )

    else:

        for (
            sanction_id,
            sanction_type,
            duration,
            reason,
            moderator_id,
            created_at
        ) in results:

            embed.add_field(
                name=f"Sanction #{sanction_id} · {sanction_name(sanction_type)}",
                value=(
                    f"**Motif :** {reason}\n"
                    f"**Durée :** {format_sanction_duration(sanction_type, duration)}\n"
                    f"**Responsable :** <@{moderator_id}>\n"
                    f"**Date :** <t:{created_at}:F>"
                ),
                inline=False
            )

    embed.set_footer(
        text="千月 // CHIZUKI • Dossiers de modération"
    )

    await interaction.response.send_message(
        embed=embed,
        ephemeral=True
    )

# =====================================================
# 千月 // CHIZUKI
# PANNEAU INTERACTIF DES SANCTIONS
# =====================================================

# Seuls Owner, Prince et les administrateurs Discord
# peuvent ouvrir le panneau complet.

def has_sanction_panel_access(member):
    return has_staff_access(member)


# ---------- AFFICHAGE DU DOSSIER ----------

async def show_sanction_file(interaction, member):

    if interaction.guild is None:
        return await interaction.response.send_message(
            "Cette action doit être effectuée sur le serveur.",
            ephemeral=True
        )

    if not has_sanction_panel_access(interaction.user):
        return await interaction.response.send_message(
            "❌ Tu n'as pas accès à ce dossier.",
            ephemeral=True
        )

    cursor.execute("""
        SELECT sanction_id, sanction_type, duration,
               reason, moderator_id, created_at
        FROM sanctions
        WHERE guild_id = ? AND member_id = ?
        ORDER BY sanction_id DESC
        LIMIT 10
    """, (interaction.guild.id, member.id))

    results = cursor.fetchall()

    embed = discord.Embed(
        title="⚖️ DOSSIER DE SANCTIONS",
        description=(
            f"**Membre :** {member.mention}\n"
            f"**Identifiant :** `{member.id}`"
        ),
        color=COLOR
    )

    embed.set_thumbnail(url=member.display_avatar.url)

    if not results:
        embed.add_field(
            name="Historique",
            value="Aucune sanction enregistrée.",
            inline=False
        )
    else:
        for sanction_id, sanction_type, duration, reason, moderator_id, created_at in results:
            embed.add_field(
                name=f"Sanction #{sanction_id} • {sanction_name(sanction_type)}",
                value=(
                    f"**Motif :** {reason}\n"
                    f"**Durée :** {format_sanction_duration(sanction_type, duration)}\n"
                    f"**Responsable :** <@{moderator_id}>\n"
                    f"**Date :** <t:{created_at}:F>"
                ),
                inline=False
            )

    embed.set_footer(
        text="千月 // CHIZUKI • Dossier confidentiel"
    )

    await interaction.response.send_message(
        embed=embed,
        view=SanctionFileView(member.id),
        ephemeral=True
    )


# ---------- ACTIONS DEPUIS LE DOSSIER ----------

class SanctionActionModal(discord.ui.Modal):

    def __init__(self, member_id, sanction_type):
        super().__init__(title=f"Demande : {sanction_name(sanction_type)}")
        self.member_id = member_id
        self.sanction_type = sanction_type

        self.reason_field = discord.ui.TextInput(
            label="Motif de la sanction",
            placeholder="Explique la raison de la demande...",
            style=discord.TextStyle.paragraph,
            max_length=400,
            required=True
        )
        self.duration_field = discord.ui.TextInput(
            label="Durée du ban ou du mute",
            placeholder="Mute : 2h ou 7j | Ban : 10min, 1j, 1sem ou vide",
            default="",
            max_length=10,
            required=(sanction_type != "ban")
        )
        self.add_item(self.reason_field)
        self.add_item(self.duration_field)

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await interaction.response.send_message(
                "Cette action doit être effectuée sur le serveur.", ephemeral=True
            )
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.", ephemeral=True
            )

        reason = self.reason_field.value.strip()
        if not reason:
            return await interaction.response.send_message(
                "❌ Le motif ne peut pas être vide.", ephemeral=True
            )
        try:
            if self.sanction_type == "ban":
                duration = parse_ban_duration(self.duration_field.value)
            elif self.sanction_type == "timeout":
                duration = parse_timeout_duration(self.duration_field.value)
            else:
                duration = 0
        except ValueError as error:
            return await interaction.response.send_message(
                f"❌ {error}", ephemeral=True
            )

        if self.sanction_type == "timeout":
            if duration < 1 or duration > 40320:
                return await interaction.response.send_message(
                    "❌ Un mute doit durer entre 1h et 28j. Utilise par exemple 2h ou 7j.", ephemeral=True
                )

        member = interaction.guild.get_member(self.member_id)
        if member is None:
            try:
                member = await interaction.guild.fetch_member(self.member_id)
            except discord.HTTPException:
                return await interaction.response.send_message(
                    "❌ Membre introuvable.", ephemeral=True
                )

        if member.id in (interaction.user.id, interaction.guild.owner_id) or member.bot:
            return await interaction.response.send_message(
                "❌ Cette demande ne peut pas être créée pour ce membre.", ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)
        request_id, error = await create_sanction_request(
            interaction.guild, interaction.user, member,
            self.sanction_type, duration, reason
        )
        if error:
            return await interaction.followup.send(f"❌ {error}", ephemeral=True)

        await interaction.followup.send(
            f"✅ Demande **#{request_id}** envoyée dans le salon des demandes. "
            "Aucune sanction ne sera appliquée avant validation par un administrateur.",
            ephemeral=True
        )


class SanctionNoteModal(discord.ui.Modal, title="Ajouter une note au dossier"):

    note_text = discord.ui.TextInput(
        label="Note interne",
        placeholder="Note visible uniquement par le staff autorisé...",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=True
    )

    def __init__(self, member_id):
        super().__init__(title="Ajouter une note au dossier")
        self.member_id = member_id

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None or not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à cette action.", ephemeral=True
            )
        note = self.note_text.value.strip()
        if not note:
            return await interaction.response.send_message(
                "La note ne peut pas être vide.", ephemeral=True
            )
        cursor.execute("""
            INSERT INTO sanction_notes (guild_id, member_id, author_id, note, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            interaction.guild.id, self.member_id, interaction.user.id, note,
            int(datetime.datetime.now().timestamp())
        ))
        db.commit()
        await interaction.response.send_message(
            "📝 Note ajoutée au dossier du membre.", ephemeral=True
        )


class SanctionMoreActions(discord.ui.Select):

    def __init__(self, member_id):
        self.member_id = member_id
        super().__init__(
            placeholder="Plus d'actions...",
            min_values=1, max_values=1,
            options=[
                discord.SelectOption(label="Kick", value="kick", emoji="👢"),
                discord.SelectOption(label="Consulter les notes", value="notes", emoji="📝")
            ]
        )

    async def callback(self, interaction: discord.Interaction):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.", ephemeral=True
            )
        action = self.values[0]
        if action == "kick":
            return await interaction.response.send_modal(
                SanctionActionModal(self.member_id, "kick")
            )

        if interaction.guild is None:
            return await interaction.response.send_message(
                "Cette action doit être effectuée sur le serveur.", ephemeral=True
            )
        cursor.execute("""
            SELECT note, author_id, created_at
            FROM sanction_notes
            WHERE guild_id = ? AND member_id = ?
            ORDER BY note_id DESC LIMIT 10
        """, (interaction.guild.id, self.member_id))
        notes = cursor.fetchall()
        embed = discord.Embed(
            title="📝 Notes internes",
            description=f"Dossier du membre `{self.member_id}`",
            color=COLOR
        )
        if not notes:
            embed.add_field(name="Notes", value="Aucune note enregistrée.", inline=False)
        else:
            for note, author_id, created_at in notes:
                embed.add_field(
                    name=f"Par <@{author_id}> • <t:{created_at}:R>",
                    value=note, inline=False
                )
        await interaction.response.send_message(embed=embed, ephemeral=True)


class SanctionFileView(discord.ui.View):

    def __init__(self, member_id):
        super().__init__(timeout=300)
        self.member_id = member_id
        self.add_item(SanctionMoreActions(member_id))

    @discord.ui.button(label="Warn", emoji="⚠️", style=discord.ButtonStyle.secondary)
    async def warn(self, interaction: discord.Interaction, button):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message("❌ Accès refusé.", ephemeral=True)
        await interaction.response.send_modal(SanctionActionModal(self.member_id, "warn"))

    @discord.ui.button(label="Mute", emoji="🔇", style=discord.ButtonStyle.primary)
    async def mute(self, interaction: discord.Interaction, button):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message("❌ Accès refusé.", ephemeral=True)
        await interaction.response.send_modal(SanctionActionModal(self.member_id, "timeout"))

    @discord.ui.button(label="Ban", emoji="🔨", style=discord.ButtonStyle.danger)
    async def ban(self, interaction: discord.Interaction, button):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message("❌ Accès refusé.", ephemeral=True)
        await interaction.response.send_modal(SanctionActionModal(self.member_id, "ban"))

    @discord.ui.button(label="Note", emoji="📝", style=discord.ButtonStyle.secondary)
    async def note(self, interaction: discord.Interaction, button):
        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message("❌ Accès refusé.", ephemeral=True)
        await interaction.response.send_modal(SanctionNoteModal(self.member_id))


# ---------- RECHERCHE PAR IDENTIFIANT ----------

class SanctionSearchModal(discord.ui.Modal):

    def __init__(self):
        super().__init__(title="Rechercher un membre")

    member_id = discord.ui.TextInput(
        label="Identifiant Discord du membre",
        placeholder="Exemple : 123456789012345678",
        max_length=20
    )

    async def on_submit(self, interaction):

        if interaction.guild is None:
            return await interaction.response.send_message(
                "Cette recherche doit être effectuée sur le serveur.",
                ephemeral=True
            )

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.",
                ephemeral=True
            )

        try:
            target_id = int(self.member_id.value.strip())

            member = interaction.guild.get_member(target_id)

            if member is None:
                member = await interaction.guild.fetch_member(target_id)

        except ValueError:
            return await interaction.response.send_message(
                "❌ Identifiant invalide.",
                ephemeral=True
            )

        except discord.NotFound:
            return await interaction.response.send_message(
                "❌ Aucun membre trouvé avec cet identifiant.",
                ephemeral=True
            )

        except discord.HTTPException:
            return await interaction.response.send_message(
                "❌ Impossible de rechercher ce membre.",
                ephemeral=True
            )

        await show_sanction_file(interaction, member)


# ---------- LISTE DES MEMBRES ----------

class SanctionMemberSelect(discord.ui.UserSelect):

    def __init__(self):
        super().__init__(
            placeholder="Sélectionner un membre...",
            min_values=1,
            max_values=1,
            custom_id="chizuki:sanction_member_select"
        )

    async def callback(self, interaction):

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.",
                ephemeral=True
            )

        member = self.values[0]

        if not isinstance(member, discord.Member):
            try:
                member = await interaction.guild.fetch_member(member.id)
            except discord.HTTPException:
                return await interaction.response.send_message(
                    "❌ Impossible de trouver ce membre.",
                    ephemeral=True
                )

        await show_sanction_file(interaction, member)
        
# ==================================================
# PANNEAU PRINCIPAL DES SANCTIONS
# ==================================================

class SanctionPanelView(discord.ui.View):

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(SanctionMemberSelect())

    @discord.ui.button(
        label="Rechercher membre avec ID",
        emoji="🔍",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:search_member"
    )
    async def search_member(self, interaction, button):

        if not has_sanction_panel_access(interaction.user):
            return await interaction.response.send_message(
                "❌ Tu n'as pas accès à ce panneau.",
                ephemeral=True
            )

        await interaction.response.send_modal(
            SanctionSearchModal()
        )

# ==================================================
# BANNIÈRE
# ==================================================

SANCTION_BANNER_URL = "https://raw.githubusercontent.com/zxhanak0/Chizuki/main/sanction.png"


# ==================================================
# COMMANDE /PANEL-SANCTIONS
# ==================================================

@bot.tree.command(
    name="panel-sanctions",
    description="Installer le panneau permanent des sanctions"
)
async def panel_sanctions(interaction: discord.Interaction):

    if not has_sanction_panel_access(interaction.user):
        return await interaction.response.send_message(
            "❌ Tu n'as pas accès au panneau de sanctions.",
            ephemeral=True
        )

    embed = discord.Embed(
        title="🔨・GESTION DES SANCTIONS",
        description=(
            "Bienvenue dans le centre de gestion des sanctions de Chizuki.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "🔎 **Rechercher un membre**\n"
            "Recherche un membre grâce à son identifiant Discord.\n\n"
            "👤 **Sélectionner un membre**\n"
            "Choisis directement un membre dans la liste.\n\n"
            "📁 **Dossier confidentiel**\n"
            "Consulte son historique et prépare une demande de sanction.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "🔒 Les dossiers sont réservés au staff autorisé."
        ),
        color=COLOR
    )

    embed.set_footer(
        text="千月 // CHIZUKI • Gestion des sanctions"
    )

    embed.set_image(url=SANCTION_BANNER_URL)

    if interaction.guild is None or interaction.channel is None:
        return await interaction.response.send_message(
            "Cette commande doit être utilisée dans un salon du serveur.",
            ephemeral=True
        )

    await interaction.response.defer(ephemeral=True)

    # Réutilise le panneau déjà installé dans ce salon lorsqu'il existe.
    cursor.execute("""
        SELECT channel_id, message_id
        FROM permanent_panels
        WHERE guild_id = ? AND panel_name = ?
    """, (interaction.guild.id, "sanctions"))
    panel_data = cursor.fetchone()

    message = None
    if panel_data and panel_data[0] == interaction.channel.id:
        try:
            message = await interaction.channel.fetch_message(panel_data[1])
            await message.edit(embed=embed, view=SanctionPanelView())
        except discord.NotFound:
            message = None

    if message is None:
        message = await interaction.channel.send(
            embed=embed,
            view=SanctionPanelView()
        )

    cursor.execute("""
        INSERT INTO permanent_panels
        (guild_id, panel_name, channel_id, message_id)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(guild_id, panel_name) DO UPDATE SET
            channel_id = excluded.channel_id,
            message_id = excluded.message_id
    """, (interaction.guild.id, "sanctions", interaction.channel.id, message.id))
    db.commit()

    await interaction.followup.send(
        "✅ Le panneau des sanctions est installé ou actualisé.",
        ephemeral=True
    )



# =====================================================
# CONFIGURATION MULTI-SERVEURS CHIZUKI
# =====================================================

class GuildRoleSelect(discord.ui.RoleSelect):
    def __init__(self, config_key, placeholder):
        super().__init__(
            placeholder=placeholder,
            min_values=0,
            max_values=25
        )
        self.config_key = config_key

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Seuls les administrateurs du serveur peuvent modifier cette configuration.",
                ephemeral=True
            )
        ids = sorted(
            role.id for role in self.values
            if role != interaction.guild.default_role and not role.managed
        )
        save_guild_config(
            interaction.guild.id,
            **{self.config_key: ",".join(map(str, ids))}
        )
        await interaction.response.send_message(
            f"Configuration enregistrée pour ce serveur : {len(ids)} rôle(s).",
            ephemeral=True
        )


class GuildRolesConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)
        self.add_item(GuildRoleSelect(
            "staff_role_ids",
            "Rôles staff : accès aux panneaux et fonctions staff"
        ))
        self.add_item(GuildRoleSelect(
            "reviewer_role_ids",
            "Rôles autorisés à valider les sanctions"
        ))


class GuildChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, config_key, placeholder, channel_types, row):
        super().__init__(
            placeholder=placeholder,
            min_values=0,
            max_values=1,
            channel_types=channel_types,
            row=row
        )
        self.config_key = config_key

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Seuls les administrateurs du serveur peuvent modifier cette configuration.",
                ephemeral=True
            )
        selected_id = self.values[0].id if self.values else None
        save_guild_config(interaction.guild.id, **{self.config_key: selected_id})
        label = self.values[0].mention if self.values else "désactivé"
        await interaction.response.send_message(
            f"Salon enregistré : {label}",
            ephemeral=True
        )


class GuildTextChannelsView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)
        text = [discord.ChannelType.text, discord.ChannelType.news]
        entries = [
            ("arrival_channel_id", "Salon des arrivées", text),
            ("departure_channel_id", "Salon des départs", text),
            ("level_channel_id", "Annonces de niveaux", text),
            ("sanction_channel_id", "Logs des sanctions", text),
            ("sanction_request_channel_id", "Demandes de sanctions", text),
        ]
        for row, (key, placeholder, types) in enumerate(entries):
            self.add_item(GuildChannelSelect(key, placeholder, types, row))


class GuildVoiceChannelsView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)
        entries = [
            ("temp_voice_channel_id", "Déclencheur des vocaux temporaires",
             [discord.ChannelType.voice, discord.ChannelType.stage_voice]),
            ("temp_category_id", "Catégorie des vocaux temporaires",
             [discord.ChannelType.category]),
            ("afk_channel_id", "Salon vocal AFK (facultatif)",
             [discord.ChannelType.voice]),
        ]
        for row, (key, placeholder, types) in enumerate(entries):
            self.add_item(GuildChannelSelect(key, placeholder, types, row))


class LevelRolesModal(discord.ui.Modal, title="Récompenses des niveaux"):
    mapping = discord.ui.TextInput(
        label="Niveau:ID du rôle",
        placeholder="5:123456789012345678,10:987654321098765432",
        style=discord.TextStyle.paragraph,
        max_length=1500,
        required=False
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Seuls les administrateurs peuvent modifier les récompenses.",
                ephemeral=True
            )
        parsed = []
        for item in self.mapping.value.split(","):
            item = item.strip()
            if not item:
                continue
            if ":" not in item:
                return await interaction.response.send_message(
                    "Format invalide. Exemple : `5:123456789012345678`.",
                    ephemeral=True
                )
            level, role_id = item.split(":", 1)
            if not level.isdigit() or not role_id.isdigit():
                return await interaction.response.send_message(
                    "Chaque entrée doit contenir un niveau et un ID de rôle numériques.",
                    ephemeral=True
                )
            role = interaction.guild.get_role(int(role_id))
            if role is None:
                return await interaction.response.send_message(
                    f"Le rôle `{role_id}` n'existe pas sur ce serveur.",
                    ephemeral=True
                )
            parsed.append(f"{int(level)}:{int(role_id)}")
        save_guild_config(
            interaction.guild.id,
            level_roles=",".join(parsed)
        )
        await interaction.response.send_message(
            "Récompenses de niveaux enregistrées pour ce serveur.",
            ephemeral=True
        )




class GuildSetupPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Rôles staff & sanctions",
        emoji="🛡️",
        style=discord.ButtonStyle.primary,
        custom_id="chizuki:setup:roles"
    )
    async def roles_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Configuration réservée aux administrateurs.", ephemeral=True
            )
        await interaction.response.send_message(
            "Sélectionne les rôles staff et les rôles autorisés à valider les sanctions.",
            view=GuildRolesConfigView(),
            ephemeral=True
        )

    @discord.ui.button(
        label="Salons texte",
        emoji="📝",
        style=discord.ButtonStyle.secondary,
        custom_id="chizuki:setup:text"
    )
    async def text_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Configuration réservée aux administrateurs.", ephemeral=True
            )
        await interaction.response.send_message(
            "Sélectionne les salons texte utilisés par Chizuki.",
            view=GuildTextChannelsView(),
            ephemeral=True
        )

    @discord.ui.button(
        label="Salons vocaux",
        emoji="🔊",
        style=discord.ButtonStyle.secondary,
        custom_id="chizuki:setup:voice"
    )
    async def voice_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Configuration réservée aux administrateurs.", ephemeral=True
            )
        await interaction.response.send_message(
            "Sélectionne le déclencheur, la catégorie des vocaux temporaires et le salon AFK.",
            view=GuildVoiceChannelsView(),
            ephemeral=True
        )

    @discord.ui.button(
        label="Récompenses de niveaux",
        emoji="⭐",
        style=discord.ButtonStyle.secondary,
        custom_id="chizuki:setup:levels"
    )
    async def levels_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Configuration réservée aux administrateurs.", ephemeral=True
            )
        await interaction.response.send_modal(LevelRolesModal())


@bot.event
async def on_guild_join(guild: discord.Guild):
    try:
        channel = discord.utils.get(guild.text_channels, name="⚙️・configuration")
        if channel is None:
            channel = await guild.create_text_channel("⚙️・configuration")
        embed = discord.Embed(
            title="千月 // CHIZUKI • Configuration du serveur",
            description=(
                "Bienvenue ! Chizuki doit être configurée pour ce serveur.\n\n"
                "Utilise les boutons ci-dessous pour choisir les rôles et les salons. "
                "Chaque serveur possède ses propres réglages."
            ),
            color=COLOR
        )
        await channel.send(embed=embed, view=GuildSetupPanel())
    except discord.Forbidden:
        print(f"[CONFIG] Permissions insuffisantes pour installer le panneau sur {guild.id}.")
    except discord.HTTPException as error:
        print(f"[CONFIG] Impossible d'installer le panneau sur {guild.id}: {error}")


@bot.tree.command(
    name="config-chizuki",
    description="Configurer les rôles staff et les validateurs de sanctions"
)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def config_chizuki(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message(
            "Configuration réservée aux administrateurs.", ephemeral=True
        )
    embed = discord.Embed(
        title="⚙️ Configuration de Chizuki",
        description=(
            "Les réglages sont enregistrés séparément pour ce serveur.\n\n"
            "Sélectionne les rôles staff et les rôles autorisés à valider les sanctions.\n"
            "Les administrateurs et le propriétaire du serveur conservent toujours l'accès."
        ),
        color=COLOR
    )
    await interaction.response.send_message(
        embed=embed,
        view=GuildRolesConfigView(),
        ephemeral=True
    )


@bot.tree.command(
    name="config-salons-texte",
    description="Configurer les salons texte utilisés par Chizuki"
)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def config_salons_texte(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message(
            "Configuration réservée aux administrateurs.", ephemeral=True
        )
    await interaction.response.send_message(
        "Sélectionne les salons à associer aux fonctions de Chizuki. "
        "Laisse un menu vide pour désactiver la fonction correspondante.",
        view=GuildTextChannelsView(),
        ephemeral=True
    )


@bot.tree.command(
    name="config-salons-vocaux",
    description="Configurer les vocaux temporaires et le salon AFK"
)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def config_salons_vocaux(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message(
            "Configuration réservée aux administrateurs.", ephemeral=True
        )
    await interaction.response.send_message(
        "Sélectionne les salons vocaux et la catégorie à utiliser.",
        view=GuildVoiceChannelsView(),
        ephemeral=True
    )


@bot.tree.command(
    name="config-niveaux",
    description="Configurer les rôles récompenses des niveaux"
)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def config_niveaux(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message(
            "Configuration réservée aux administrateurs.", ephemeral=True
        )
    await interaction.response.send_modal(LevelRolesModal())


setup_ticket_system(
    bot,
    db,
    cursor,
    set(),
    COLOR
)

setup_recruitment_system(
    bot,
    db,
    cursor,
    get_guild_config,
    COLOR
)
# =====================================================
# INSTALLATION AUTOMATIQUE DE LA STRUCTURE DU SERVEUR
# =====================================================

@bot.tree.command(
    name="installer-structure",
    description="Installer automatiquement les catégories et salons du serveur"
)
@app_commands.checks.has_permissions(manage_guild=True)
async def installer_structure(interaction: discord.Interaction):

    guild = interaction.guild

    if guild is None:
        await interaction.response.send_message(
            "Cette commande doit être utilisée sur un serveur.",
            ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)

    structure = {
        "📌 INFORMATIONS": [
            "📢・annonces",
            "📋・présentation",
            "🔗・invitation"
        ],

        "💬 COMMUNAUTÉ": [
            "💬・discussion",
            "🤖・commandes",
            "⭐・avis"
        ],

        "🛠️ SUPPORT": [
            "🎫・tickets",
            "📨・demandes",
            "📜・règlement"
        ],

        "🔒 ADMINISTRATION": [
            "📊・statistiques",
            "📝・logs",
            "⚙️・configuration"
        ]
    }

    categories_creees = 0
    salons_crees = 0

    for category_name, channels in structure.items():

        category = discord.utils.get(
            guild.categories,
            name=category_name
        )

        if category is None:
            category = await guild.create_category(
                name=category_name
            )
            categories_creees += 1

        for channel_name in channels:

            existing = discord.utils.get(
                category.text_channels,
                name=channel_name
            )

            if existing is None:
                await guild.create_text_channel(
                    name=channel_name,
                    category=category
                )
                salons_crees += 1

    config_channel = discord.utils.get(
        guild.text_channels,
        name="⚙️・configuration"
    )
    if config_channel is not None:
        await config_channel.send(
            embed=discord.Embed(
                title="千月 // CHIZUKI • Configuration",
                description=(
                    "Configure les rôles et les salons de Chizuki pour ce serveur. "
                    "Les réglages restent indépendants des autres serveurs."
                ),
                color=COLOR
            ),
            view=GuildSetupPanel()
        )

    embed = discord.Embed(
        title="千月 // Chizuki",
        description=(
            "La structure du serveur a été installée !\n\n"
            f"📁 Catégories créées : **{categories_creees}**\n"
            f"📝 Salons créés : **{salons_crees}**"
        ),
        color=discord.Color.from_rgb(220, 40, 65)
    )

    await interaction.followup.send(
        embed=embed,
        ephemeral=True
    )


@installer_structure.error
async def installer_structure_error(
    interaction: discord.Interaction,
    error
):
    if isinstance(error, app_commands.MissingPermissions):
        message = "Tu dois avoir la permission **Gérer le serveur**."
    else:
        message = "Une erreur est survenue pendant l'installation."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(
            message,
            ephemeral=True
        )
        
bot.run(TOKEN)
