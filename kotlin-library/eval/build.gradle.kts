plugins {
    alias(libs.plugins.kotlin.jvm)
    alias(libs.plugins.kotlin.serialization)
    application
}

dependencies {
    implementation(project(":core"))
    implementation(project(":provider-openai"))
    implementation(project(":provider-gemini"))
    implementation(libs.coroutines.core)
}

kotlin { jvmToolchain(21) }

application { mainClass.set("dev.typedllm.eval.MainKt") }
