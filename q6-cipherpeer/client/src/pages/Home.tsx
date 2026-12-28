import { ChatWorkspace } from "@/components/ChatWorkspace";
import { LobbyView } from "@/components/LobbyView";
import { useCipherSession } from "@/hooks/useCipherSession";

export default function Home() {
  const session = useCipherSession();

  if (session.phase === "lobby" || session.phase === "connecting_ws" || session.phase === "error") {
    return (
      <LobbyView
        webCryptoSupported={session.webCryptoSupported}
        roomCode={session.roomCode}
        setRoomCode={session.setRoomCode}
        errorMessage={session.errorMessage}
        urlScrubbedNotice={session.urlScrubbedNotice}
        forceBlindRelay={session.forceBlindRelay}
        setForceBlindRelay={session.setForceBlindRelay}
        isConnecting={session.phase === "connecting_ws"}
        onGenerateCode={session.generateFreshRoomCode}
        onJoin={() => void session.joinRoom()}
      />
    );
  }

  return (
    <ChatWorkspace
      phase={session.phase}
      roomCode={session.roomCode}
      roomHash={session.roomHash}
      peerId={session.peerId}
      remotePeerId={session.remotePeerId}
      transportMode={session.transportMode}
      forceBlindRelay={session.forceBlindRelay}
      setForceBlindRelay={session.setForceBlindRelay}
      epoch={session.epoch}
      safetyNumber={session.safetyNumber}
      safetyHashFull={session.safetyHashFull}
      identiconMatrix={session.identiconMatrix}
      isLocalPkLow={session.isLocalPkLow}
      isCurrentEpochVerified={session.isCurrentEpochVerified}
      onToggleVerify={session.toggleVerifyCurrentEpoch}
      rekeyInProgress={session.rekeyInProgress}
      onInitiateRekey={() => void session.initiateRekey()}
      hasSentAnyMessage={session.hasSentAnyMessage}
      messages={session.messages}
      wiretapEvents={session.wiretapEvents}
      relayCiphertextCount={session.relayCiphertextCount}
      stats={session.stats}
      autoBlurOnHidden={session.autoBlurOnHidden}
      setAutoBlurOnHidden={session.setAutoBlurOnHidden}
      curtainActive={session.curtainActive}
      setCurtainActive={session.setCurtainActive}
      buildInviteUrl={session.buildInviteUrl}
      onSendMessage={session.sendMessage}
      onInjectTamperedCiphertext={() => void session.injectTamperedCiphertext()}
      onInjectTamperedAad={() => void session.injectTamperedAad()}
      onInjectReplayAttack={session.injectReplayAttack}
      onPanicWipe={session.panicWipe}
    />
  );
}
