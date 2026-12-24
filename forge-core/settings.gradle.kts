// forge-core links Umamo's modules straight from the pinned submodule through a composite build.
rootProject.name = "forge-core"

pluginManagement {
	repositories {
		google()
		mavenCentral()
		gradlePluginPortal()
	}
}

dependencyResolutionManagement {
	repositories {
		google()
		mavenCentral()
	}
}

includeBuild("../vendor/umamo") {
	dependencySubstitution {
		substitute(module("org.umamo:format")).using(project(":format"))
		substitute(module("org.umamo:runtime")).using(project(":runtime"))
		substitute(module("org.umamo:geometry")).using(project(":geometry"))
		substitute(module("org.umamo:interop")).using(project(":interop"))
		substitute(module("org.umamo:render")).using(project(":render"))
		substitute(module("org.umamo:edit")).using(project(":edit"))
	}
}
