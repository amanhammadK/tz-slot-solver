import OpenAI from "openai";

const DEFAULT_MODEL = "gpt-4o-mini";
const DEFAULT_BASE_URL = "https://api.openai.com/v1";

let client = null;
let model = DEFAULT_MODEL;

function getApiKey() {
    return process.env.OPENAI_API_KEY || process.env.LITELLM_API_KEY || "";
}

function getBaseUrl() {
    return process.env.LITELLM_BASE_URL || process.env.OPENAI_BASE_URL || DEFAULT_BASE_URL;
}

export function getLLMClient() {
    if (!client) {
        client = new OpenAI({
            apiKey: getApiKey(),
            baseURL: getBaseUrl()
        });
    }
    return client;
}

export function getModel() {
    return process.env.LLM_MODEL || DEFAULT_MODEL;
}

export function resetLLMClient() {
    client = null;
}
