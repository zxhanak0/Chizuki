
import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
import os
import random
import asyncio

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

db.commit()

temp_channels = {}
persistent_view_registered = False


def get_profile(user_id):
    cursor.execute(
        "SELECT xp, level, messages FROM profiles WHERE user_id = ?",
        (user_id,)
    )

    result = cursor.fetchone()

    if result is None:
        cursor.execute(
            "INSERT INTO profiles (user_id) VALUES (?)",
            (user_id,)
        )
        db.commit()
        return 0, 1, 0

    return result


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

    # Enregistrement du panneau persistant
    if not persistent_view_registered:
        bot.add_view(VoicePanel())
        persistent_view_registered = True

    try:
        synced = await bot.tree.sync()
        print(f"{len(synced)} commandes synchronisées.")
        print(f"{len(temp_channels)} vocaux temporaires récupérés.")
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
    xp, level, messages = get_profile(user_id)

    # Gain d'XP aléatoire
    xp += random.randint(5, 15)
    messages += 1

    # Salon des annonces de niveaux
    level_channel = message.guild.get_channel(
        LEVEL_CHANNEL_ID
    )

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

        if level in LEVEL_ROLES:

            role_id = LEVEL_ROLES[level]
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
        WHERE user_id = ?
    """, (xp, level, messages, user_id))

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
    xp, level, messages = get_profile(user.id)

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

    cursor.execute("""
        SELECT user_id, level, xp
        FROM profiles
        ORDER BY level DESC, xp DESC
        LIMIT 10
    """)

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

    xp, level, messages = get_profile(membre.id)

    xp += montant

    while xp >= level * 100:
        xp -= level * 100
        level += 1

    cursor.execute("""
        UPDATE profiles
        SET xp = ?, level = ?
        WHERE user_id = ?
    """, (xp, level, membre.id))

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
        if not member.voice or not member.voice.self_mute:
            return

        # Ne pas déplacer quelqu'un déjà dans le salon AFK.
        if member.voice.channel.id == AFK_CHANNEL_ID:
            return

        afk_channel = member.guild.get_channel(AFK_CHANNEL_ID)

        if not isinstance(afk_channel, discord.VoiceChannel):
            print("Erreur : salon AFK introuvable.")
            return

        # Retire le timer avant le déplacement.
        if mute_tasks.get(member.id) is current_task:
            mute_tasks.pop(member.id, None)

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
        if mute_tasks.get(member.id) is current_task:
            mute_tasks.pop(member.id, None)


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

        old_task = mute_tasks.pop(member.id, None)

        if old_task:
            old_task.cancel()

    # Si le membre est toujours mute personnellement,
    # on démarre un nouveau compte à rebours.
    if (
        after.channel
        and after.self_mute
        and after.channel.id != AFK_CHANNEL_ID
        and member.id not in mute_tasks
    ):
        mute_tasks[member.id] = asyncio.create_task(
            move_to_afk(member)
        )

        print(f"Compte à rebours AFK lancé pour {member}.")

    # ==========================================
    # CREATION AUTOMATIQUE DES VOCAUX
    # ==========================================

    # Le membre rejoint le salon de création
    if after.channel and after.channel.id == TEMP_VOICE_CHANNEL_ID:

        category = member.guild.get_channel(TEMP_CATEGORY_ID)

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
                (channel_id, owner_id)
                VALUES (?, ?)
            """, (channel.id, member.id))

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
# LANCEMENT
# ==========================================

# ==========================================
# ARRIVÉES ET DÉPARTS
# ==========================================

ARRIVAL_CHANNEL_ID = 1540031920015155240
DEPARTURE_CHANNEL_ID = 1540032204652941322


@bot.event
async def on_member_join(member):

    channel = member.guild.get_channel(ARRIVAL_CHANNEL_ID)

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

    channel = member.guild.get_channel(DEPARTURE_CHANNEL_ID)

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

bot.run(TOKEN)


