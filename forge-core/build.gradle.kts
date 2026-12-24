plugins {
	kotlin("jvm") version "2.4.20"
	kotlin("plugin.serialization") version "2.4.20"
	application
}

kotlin {
	jvmToolchain(21)
}

dependencies {
	implementation("org.umamo:interop")
	implementation("org.umamo:render")
	implementation("org.umamo:edit")
	implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.11.0")
	testImplementation(kotlin("test"))
}

application {
	mainClass.set("forge.core.MainKt")
	applicationName = "forge-core"
	applicationDefaultJvmArgs = listOf("-Xmx6g")
}

tasks.test {
	useJUnitPlatform()
}
