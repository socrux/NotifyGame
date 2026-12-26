package notifygame;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.entity.event.v1.ServerLivingEntityEvents;
import net.fabricmc.fabric.api.event.Event;

import net.minecraft.core.BlockPos;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.ServerPlayer;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** Pour NotifyGame, à chaque mort : écrit les statistiques sur le disque (Minecraft attend sinon jusqu'à 5 minutes) et le lieu dans le log. */
public final class StatsALaMort implements ModInitializer {
	private static final Logger JOURNAL = LoggerFactory.getLogger("notifygame_stats");

	@Override
	public void onInitialize() {
		Identifier avant = Identifier.fromNamespaceAndPath("notifygame_stats", "avant");  // avant que HardcoreReset change de monde
		ServerLivingEntityEvents.ALLOW_DEATH.addPhaseOrdering(avant, Event.DEFAULT_PHASE);
		ServerLivingEntityEvents.ALLOW_DEATH.register(avant, (mort, source, degats) -> {
			if (mort instanceof ServerPlayer joueur) {
				joueur.level().getServer().getPlayerList().getPlayers().forEach(j -> j.getStats().save());
				BlockPos lieu = joueur.blockPosition();
				JOURNAL.info("Mort de {} : {} {} {} {} niveau {}", joueur.getScoreboardName(),
					joueur.level().dimension().identifier().getPath(), lieu.getX(), lieu.getY(), lieu.getZ(), joueur.experienceLevel);
			}
			return true;
		});
	}
}
