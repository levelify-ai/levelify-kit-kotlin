// A clean Android app that fetches the published kit the way Levelify's Android app does:
// the dependencyResolutionManagement block below holds the app's `levelify` lines word for word,
// so ai.levelify comes only from https://maven.levelify.ai and that repository is asked for nothing else.
pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
        exclusiveContent {
            forRepository { maven("https://maven.levelify.ai") { name = "levelify" } }
            filter { includeGroup("ai.levelify") }
        }
    }
}

rootProject.name = "levelify-kit-fetch-check"

include(":app")
