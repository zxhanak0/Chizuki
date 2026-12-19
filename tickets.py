import discord
from discord import app_commands
import sqlite3
import datetime
import asyncio
import re

SUPPORT_BANNER_URL = "https://raw.githubusercontent.com/zxhanak0/Chizuki/main/support.png"
TICKET_LIMIT_PER_MEMBER = 2

TICKET_TYPES = {
    "support": ("⚙️", "Aide / Support"),
    "partenariat": ("🤝", "Partenariat"),
    "signalement": ("🚨", "Signalement"),
}

def setup_ticket_system(bot, db, cursor, staff_role_ids, color):
    """Enregistre le système de tickets séparé sur le bot existant."""

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL UNIQUE,
        user_id INTEGER NOT NULL,
        category TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        claimed_by INTEGER,
        created_at INTEGER NOT NULL,
        closed_at INTEGER
    )
    """)
    db.commit()

    def is_staff(member):
        return (
            isinstance(member, discord.Member)
            and (
                member.guild_permissions.administrator
                or member.id == member.guild.owner_id
                or any(role.id in staff_role_ids for role in member.roles)
            )
        )

    def make_embed(title, description):
        return discord.Embed(title=title, description=description, color=color)

    def get_ticket(channel_id):
        cursor.execute("""
            SELECT ticket_id, guild_id, user_id, category, status, claimed_by
            FROM tickets WHERE channel_id = ?
        """, (channel_id,))
        return cursor.fetchone()

    class TicketForm(discord.ui.Modal):
        def __init__(self, ticket_type):
            self.ticket_type = ticket_type
            _, label = TICKET_TYPES[ticket_type]
            super().__init__(title=f"Créer un ticket · {label}")

            self.subject = discord.ui.TextInput(
                label="Sujet de la demande",
                placeholder="Résume ta demande en quelques mots",
                max_length=100,
                required=True
            )
            self.details = discord.ui.TextInput(
                label="Description détaillée",
                placeholder="Explique clairement ta demande...",
                style=discord.TextStyle.paragraph,
                max_length=1500,
                required=True
            )
            self.evidence = discord.ui.TextInput(
                label="Preuves / liens (facultatif)",
                placeholder="Ajoute des liens si tu en as",
                style=discord.TextStyle.paragraph,
                max_length=700,
                required=False
            )
            self.add_item(self.subject)
            self.add_item(self.details)
            self.add_item(self.evidence)

        async def on_submit(self, interaction):
            guild = interaction.guild
            if guild is None:
                return await interaction.response.send_message(
                    "Ce formulaire doit être utilisé sur le serveur.", ephemeral=True
                )

            cursor.execute("""
                SELECT COUNT(*) FROM tickets
                WHERE guild_id = ? AND user_id = ? AND status = 'open'
            """, (guild.id, interaction.user.id))
            if cursor.fetchone()[0] >= TICKET_LIMIT_PER_MEMBER:
                return await interaction.response.send_message(
                    f"Tu as déjà {TICKET_LIMIT_PER_MEMBER} tickets ouverts.",
                    ephemeral=True
                )

            await interaction.response.defer(ephemeral=True)

            # Catégorie dédiée créée automatiquement si elle n'existe pas.
            category = discord.utils.get(guild.categories, name="🎫 SUPPORT ・ TICKETS")
            if category is None:
                try:
                    category = await guild.create_category("🎫 SUPPORT ・ TICKETS")
                except discord.Forbidden:
                    return await interaction.followup.send(
                        "Chizuki n'a pas la permission de créer une catégorie.",
                        ephemeral=True
                    )

            bot_member = guild.me
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                interaction.user: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True,
                    read_message_history=True, attach_files=True,
                    embed_links=True
                ),
            }
            if bot_member:
                overwrites[bot_member] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True,
                    read_message_history=True, manage_channels=True,
                    manage_messages=True
                )

            # Staff : lecture autorisée, écriture interdite avant prise en charge.
            for role_id in staff_role_ids:
                role = guild.get_role(role_id)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(
                        view_channel=True, send_messages=False,
                        read_message_history=True, attach_files=False,
                        embed_links=False
                    )

            safe_name = re.sub(r"[^a-z0-9-]", "-", interaction.user.name.lower())
            safe_name = re.sub(r"-+", "-", safe_name).strip("-")[:24] or "membre"
            emoji, _ = TICKET_TYPES[self.ticket_type]
            stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%H%M")
            channel = None

            try:
                channel = await guild.create_text_channel(
                    name=f"{emoji}-{self.ticket_type}-{safe_name}-{stamp}",
                    category=category,
                    overwrites=overwrites,
                    topic=f"Ticket {self.ticket_type} | Auteur: {interaction.user.id}"
                )

                created_at = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
                cursor.execute("""
                    INSERT INTO tickets
                    (guild_id, channel_id, user_id, category, status, created_at)
                    VALUES (?, ?, ?, ?, 'open', ?)
                """, (guild.id, channel.id, interaction.user.id,
                      self.ticket_type, created_at))
                db.commit()
                ticket_id = cursor.lastrowid

                banner = discord.Embed(color=color)
                banner.set_image(url=SUPPORT_BANNER_URL)

                info = make_embed(
                    f"{emoji} {TICKET_TYPES[self.ticket_type][1]} · Ticket #{ticket_id}",
                    "Ta demande a bien été créée. Un membre du staff pourra la prendre en charge."
                )
                info.add_field(name="Membre", value=interaction.user.mention, inline=True)
                info.add_field(name="Sujet", value=self.subject.value, inline=True)
                info.add_field(name="Description", value=self.details.value, inline=False)
                info.add_field(
                    name="Preuves / liens",
                    value=self.evidence.value.strip() or "Aucune preuve fournie.",
                    inline=False
                )
                info.add_field(name="Statut", value="🟠 En attente de prise en charge", inline=False)
                info.set_footer(text="千月 // CHIZUKI • Support")

                await channel.send(
                    content=interaction.user.mention,
                    embeds=[banner, info],
                    view=TicketControls()
                )
                await interaction.followup.send(
                    f"Ton ticket a été créé : {channel.mention}", ephemeral=True
                )

            except discord.Forbidden:
                if channel:
                    try:
                        await channel.delete(reason="Échec de création du ticket")
                    except discord.HTTPException:
                        pass
                await interaction.followup.send(
                    "Chizuki n'a pas les permissions nécessaires. Vérifie Gérer les salons.",
                    ephemeral=True
                )
            except Exception:
                if channel:
                    try:
                        await channel.delete(reason="Erreur pendant la création du ticket")
                    except discord.HTTPException:
                        pass
                raise

    class TicketPanel(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(
            label="Aide / Support", emoji="⚙️",
            style=discord.ButtonStyle.primary,
            custom_id="chizuki:tickets:new:support"
        )
        async def support(self, interaction, button):
            await interaction.response.send_modal(TicketForm("support"))

        @discord.ui.button(
            label="Partenariat", emoji="🤝",
            style=discord.ButtonStyle.primary,
            custom_id="chizuki:tickets:new:partenariat"
        )
        async def partnership(self, interaction, button):
            await interaction.response.send_modal(TicketForm("partenariat"))

        @discord.ui.button(
            label="Signalement", emoji="🚨",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:new:signalement"
        )
        async def report(self, interaction, button):
            await interaction.response.send_modal(TicketForm("signalement"))

    class TicketControls(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(
            label="Prendre en charge", emoji="🙋",
            style=discord.ButtonStyle.success,
            custom_id="chizuki:tickets:claim"
        )
        async def claim(self, interaction, button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff.", ephemeral=True
                )
            row = get_ticket(interaction.channel_id)
            if not row or row[4] != "open":
                return await interaction.response.send_message(
                    "Ce ticket n'est pas ouvert.", ephemeral=True
                )
            if row[5] and row[5] != interaction.user.id:
                return await interaction.response.send_message(
                    f"Déjà pris en charge par <@{row[5]}>.", ephemeral=True
                )

            await interaction.channel.set_permissions(
                interaction.user,
                view_channel=True, send_messages=True,
                read_message_history=True, attach_files=True,
                embed_links=True
            )
            cursor.execute(
                "UPDATE tickets SET claimed_by = ? WHERE channel_id = ?",
                (interaction.user.id, interaction.channel_id)
            )
            db.commit()
            await interaction.response.send_message(
                f"🙋 Ticket pris en charge par {interaction.user.mention}."
            )

        @discord.ui.button(
            label="Libérer", emoji="↩️",
            style=discord.ButtonStyle.secondary,
            custom_id="chizuki:tickets:release"
        )
        async def release(self, interaction, button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff.", ephemeral=True
                )
            row = get_ticket(interaction.channel_id)
            if not row:
                return await interaction.response.send_message("Ticket introuvable.", ephemeral=True)
            if row[5] != interaction.user.id and not interaction.user.guild_permissions.administrator:
                return await interaction.response.send_message(
                    "Seul le responsable ou un administrateur peut libérer ce ticket.",
                    ephemeral=True
                )

            # Retire le droit individuel d'écriture du responsable.
            await interaction.channel.set_permissions(interaction.user, overwrite=None)
            cursor.execute(
                "UPDATE tickets SET claimed_by = NULL WHERE channel_id = ?",
                (interaction.channel_id,)
            )
            db.commit()
            await interaction.response.send_message(
                "Le ticket est de nouveau en attente. Le staff ne peut plus y écrire."
            )

        @discord.ui.button(
            label="Fermer", emoji="🔒",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:close"
        )
        async def close(self, interaction, button):
            row = get_ticket(interaction.channel_id)
            if not row or row[4] != "open":
                return await interaction.response.send_message(
                    "Ticket déjà fermé ou introuvable.", ephemeral=True
                )
            if interaction.user.id != row[2] and not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Seul l'auteur ou le staff peut fermer ce ticket.", ephemeral=True
                )

            cursor.execute("""
                UPDATE tickets SET status = 'closed', closed_at = ?
                WHERE channel_id = ?
            """, (int(datetime.datetime.now(datetime.timezone.utc).timestamp()),
                  interaction.channel_id))
            db.commit()

            member = interaction.guild.get_member(row[2])
            if member:
                await interaction.channel.set_permissions(
                    member, view_channel=True, send_messages=False,
                    read_message_history=True
                )
            await interaction.response.send_message(
                f"🔒 Ticket fermé par {interaction.user.mention}."
            )

        @discord.ui.button(
            label="Supprimer", emoji="🗑️",
            style=discord.ButtonStyle.danger,
            custom_id="chizuki:tickets:delete"
        )
        async def delete(self, interaction, button):
            if not is_staff(interaction.user):
                return await interaction.response.send_message(
                    "Action réservée au staff.", ephemeral=True
                )
            row = get_ticket(interaction.channel_id)
            if not row:
                return await interaction.response.send_message("Ticket introuvable.", ephemeral=True)
            await interaction.response.send_message(
                "Suppression du salon dans 3 secondes.", ephemeral=True
            )
            await asyncio.sleep(3)
            await interaction.channel.delete(reason=f"Ticket supprimé par {interaction.user}")

    # Enregistre les vues persistantes au chargement du module.
    bot.add_view(TicketPanel())
    bot.add_view(TicketControls())

    @bot.tree.command(
        name="panel-tickets",
        description="Installer ou actualiser le panneau de tickets"
    )
    async def panel_tickets(interaction: discord.Interaction):
        if interaction.guild is None or interaction.channel is None:
            return await interaction.response.send_message(
                "Commande utilisable uniquement sur le serveur.", ephemeral=True
            )
        if not is_staff(interaction.user):
            return await interaction.response.send_message(
                "Installation réservée au staff.", ephemeral=True
            )

        embed = make_embed(
            "🛡️ Signalement & aide",
            "Choisis une catégorie. Un formulaire s'ouvrira avant la création de ton salon privé.\n\n"
            "⚙️ **Aide / Support**\nUne question ou un problème.\n\n"
            "🤝 **Partenariat**\nProposer un partenariat.\n\n"
            "🚨 **Signalement**\nSignaler un membre ou un comportement.\n\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )
        embed.set_footer(text=f"{TICKET_LIMIT_PER_MEMBER} tickets ouverts maximum par membre")
        banner = discord.Embed(color=color)
        banner.set_image(url=SUPPORT_BANNER_URL)

        await interaction.response.defer(ephemeral=True)
        cursor.execute("""
            SELECT channel_id, message_id FROM permanent_panels
            WHERE panel_name = 'tickets'
        """)
        saved = cursor.fetchone()
        message = None
        if saved and saved[0] == interaction.channel.id:
            try:
                message = await interaction.channel.fetch_message(saved[1])
                await message.edit(embeds=[banner, embed], view=TicketPanel())
            except discord.NotFound:
                message = None

        if message is None:
            message = await interaction.channel.send(
                embeds=[banner, embed], view=TicketPanel()
            )

        cursor.execute("""
            INSERT OR REPLACE INTO permanent_panels
            (panel_name, channel_id, message_id) VALUES ('tickets', ?, ?)
        """, (interaction.channel.id, message.id))
        db.commit()
        await interaction.followup.send(
            "Panneau de tickets installé ou actualisé.", ephemeral=True
        )

    return panel_tickets
