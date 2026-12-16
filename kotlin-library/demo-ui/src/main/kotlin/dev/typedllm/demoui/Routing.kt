package dev.typedllm.demoui

import dev.typedllm.ProviderException
import dev.typedllm.UnsupportedTypeException
import io.ktor.http.HttpStatusCode
import io.ktor.server.application.Application
import io.ktor.server.http.content.staticResources
import io.ktor.server.request.receive
import io.ktor.server.response.respond
import io.ktor.server.routing.get
import io.ktor.server.routing.post
import io.ktor.server.routing.route
import io.ktor.server.routing.routing

private const val MAX_PROMPT_CHARS = 4_000

fun Application.configureRouting(service: DemoService) {
    routing {
        route("/api") {
            get("/target") { call.respond(service.target) }
            get("/targets") { call.respond(service.targets()) }

            get("/scenarios") { call.respond(service.scenarios()) }
            post("/scenarios/{id}/run") {
                val result = service.runScenario(call.parameters["id"].orEmpty())
                if (result == null) call.respond(HttpStatusCode.NotFound) else call.respond(result)
            }

            get("/live/models") { call.respond(service.liveModels()) }
            get("/live/formats") { call.respond(service.liveFormats()) }
            post("/live/run") {
                val request = call.receive<LiveRunRequest>()
                if (request.prompt.isBlank() || request.prompt.length > MAX_PROMPT_CHARS) {
                    call.respond(HttpStatusCode.BadRequest, ApiError("Enter a prompt under $MAX_PROMPT_CHARS characters."))
                    return@post
                }
                if (!service.hasTarget(request.targetId)) {
                    call.respond(HttpStatusCode.BadRequest, ApiError("Unknown class '${request.targetId}'."))
                    return@post
                }
                if (!service.hasFormat(request.format)) {
                    call.respond(HttpStatusCode.BadRequest, ApiError("Unknown format '${request.format}'."))
                    return@post
                }
                try {
                    val result = service.runLive(request.prompt, request.modelId, request.targetId, request.safeguards, request.format)
                    if (result == null) call.respond(HttpStatusCode.NotFound) else call.respond(result)
                } catch (e: UnsupportedTypeException) {
                    // The format can't hold this class (CSV and nested data): refused before any model call.
                    call.respond(HttpStatusCode.BadRequest, ApiError(e.message ?: "This format can't represent that class."))
                } catch (e: ProviderException) {
                    call.respond(HttpStatusCode.BadGateway, ApiError(e.message ?: "The model provider failed."))
                }
            }
        }
        staticResources("/", "static")
    }
}
