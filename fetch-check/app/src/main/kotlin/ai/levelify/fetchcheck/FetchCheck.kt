package ai.levelify.fetchcheck

import ai.levelify.kit.ManifestReadOutcome
import ai.levelify.kit.ManifestReader

// Compiles only if the fetched kit brings its planner classes onto the app's classpath.
object FetchCheck {
    fun readManifest(manifestBytes: ByteArray, expectedSha256: String): ManifestReadOutcome =
        ManifestReader.read(manifestBytes, expectedSha256)
}
