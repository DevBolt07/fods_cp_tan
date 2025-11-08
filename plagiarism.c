#include "plagiarism.h"

// ================== Linked List ==================
LinkedList* create_linked_list() {
    LinkedList* list = (LinkedList*)malloc(sizeof(LinkedList));
    if (!list) return NULL;
    list->head = list->tail = NULL;
    list->size = 0;
    return list;
}

void list_add(LinkedList* list, const char* token) {
    if (!list || !token) return;
    TokenNode* newNode = (TokenNode*)malloc(sizeof(TokenNode));
    if (!newNode) return;

    strncpy(newNode->token, token, MAX_TOKEN_LENGTH - 1);
    newNode->token[MAX_TOKEN_LENGTH - 1] = '\0';
    newNode->next = NULL;

    if (!list->head) {
        list->head = list->tail = newNode;
    } else {
        list->tail->next = newNode;
        list->tail = newNode;
    }
    list->size++;
}

void free_list(LinkedList* list) {
    if (!list) return;
    TokenNode* current = list->head;
    while (current) {
        TokenNode* next = current->next;
        free(current);
        current = next;
    }
    free(list);
}

// ================== Hash Set ==================
HashSet* create_hash_set(int size) {
    HashSet* set = (HashSet*)malloc(sizeof(HashSet));
    if (!set) return NULL;
    set->size = size;
    set->count = 0;
    set->table = (KGram**)calloc(size, sizeof(KGram*));
    return set;
}

unsigned int hash_function(const char* str) {
    unsigned int hash = 5381;
    int c;
    while ((c = (unsigned char)*str++))
        hash = ((hash << 5) + hash) + c; // hash * 33 + c
    return hash;
}

int hash_set_add(HashSet* set, const char* kgram) {
    if (!set || !kgram) return 0;
    unsigned int index = hash_function(kgram) % set->size;

    KGram* current = set->table[index];
    while (current) {
        if (strcmp(current->gram, kgram) == 0)
            return 0; // already exists
        current = current->next;
    }

    KGram* newKGram = (KGram*)malloc(sizeof(KGram));
    if (!newKGram) return 0;
    strncpy(newKGram->gram, kgram, sizeof(newKGram->gram) - 1);
    newKGram->gram[sizeof(newKGram->gram) - 1] = '\0';
    newKGram->next = set->table[index];
    set->table[index] = newKGram;
    set->count++;
    return 1;
}

int hash_set_contains(HashSet* set, const char* kgram) {
    if (!set || !kgram) return 0;
    unsigned int index = hash_function(kgram) % set->size;
    KGram* current = set->table[index];
    while (current) {
        if (strcmp(current->gram, kgram) == 0)
            return 1;
        current = current->next;
    }
    return 0;
}

int hash_set_intersection_size(HashSet* set1, HashSet* set2) {
    if (!set1 || !set2) return 0;
    int count = 0;
    for (int i = 0; i < set1->size; i++) {
        KGram* node = set1->table[i];
        while (node) {
            if (hash_set_contains(set2, node->gram))
                count++;
            node = node->next;
        }
    }
    return count;
}

int hash_set_union_size(HashSet* set1, HashSet* set2) {
    if (!set1 || !set2) return 0;
    return set1->count + set2->count - hash_set_intersection_size(set1, set2);
}

void free_hash_set(HashSet* set) {
    if (!set) return;
    for (int i = 0; i < set->size; i++) {
        KGram* current = set->table[i];
        while (current) {
            KGram* next = current->next;
            free(current);
            current = next;
        }
    }
    free(set->table);
    free(set);
}

// ================== Document ==================
Document* create_document(const char* filename) {
    Document* doc = (Document*)malloc(sizeof(Document));
    if (!doc) return NULL;
    strncpy(doc->filename, filename, MAX_FILENAME_LENGTH - 1);
    doc->filename[MAX_FILENAME_LENGTH - 1] = '\0';
    doc->tokens = create_linked_list();
    doc->kgrams = create_hash_set(HASH_TABLE_SIZE);
    doc->token_count = 0;
    doc->kgram_count = 0;
    return doc;
}

void to_lowercase(char* str) {
    for (int i = 0; str[i]; i++)
        str[i] = tolower((unsigned char)str[i]);
}

void remove_punctuation(char* str) {
    int j = 0;
    for (int i = 0; str[i]; i++) {
        if (isalpha(str[i]) || isspace(str[i]) || str[i] == '\'')
            str[j++] = str[i];
    }
    str[j] = '\0';
}

int is_stopword(const char* word) {
    const char* stopwords[] = {
        "a", "an", "the", "and", "or", "in", "on", "at", "to", "for", "of", "with",
        "by", "as", "is", "was", "were", "be", "been", "have", "has", "had", "do",
        "does", "did", "will", "would", "could", "should", "may", "might", "can",
        "am", "are", "it", "he", "she", "we", "they", "you", "this", "that",
        "these", "those", "his", "her", "their", "its", "our", "my", "your"
    };
    int n = sizeof(stopwords) / sizeof(stopwords[0]);
    for (int i = 0; i < n; i++)
        if (strcmp(word, stopwords[i]) == 0)
            return 1;
    return 0;
}

void preprocess_document(Document* doc, const char* text) {
    if (!doc || !text) return;

    char buffer[MAX_TOKEN_LENGTH] = "";
    int j = 0;

    char copy[MAX_STRING_LENGTH];
    strncpy(copy, text, MAX_STRING_LENGTH - 1);
    copy[MAX_STRING_LENGTH - 1] = '\0';

    to_lowercase(copy);
    remove_punctuation(copy);

    for (int i = 0; copy[i]; i++) {
        if (isspace(copy[i])) {
            if (j > 0) {
                buffer[j] = '\0';
                if (!is_stopword(buffer)) {
                    list_add(doc->tokens, buffer);
                    doc->token_count++;
                }
                j = 0;
            }
        } else {
            if (j < MAX_TOKEN_LENGTH - 1)
                buffer[j++] = copy[i];
        }
    }

    if (j > 0) {
        buffer[j] = '\0';
        if (!is_stopword(buffer)) {
            list_add(doc->tokens, buffer);
            doc->token_count++;
        }
    }
}

void generate_kgrams(Document* doc, int k) {
    if (!doc || doc->token_count < k) return;

    TokenNode* current = doc->tokens->head;
    while (current) {
        TokenNode* temp = current;
        char kgram[MAX_TOKEN_LENGTH * 10] = "";
        for (int i = 0; i < k; i++) {
            if (!temp) return;
            strcat(kgram, temp->token);
            if (i < k - 1) strcat(kgram, " ");
            temp = temp->next;
        }
        if (hash_set_add(doc->kgrams, kgram))
            doc->kgram_count++;
        current = current->next;
    }
}

void free_document(Document* doc) {
    if (!doc) return;
    free_list(doc->tokens);
    free_hash_set(doc->kgrams);
    free(doc);
}

// ================== Similarity Algorithms ==================
double jaccard_similarity(HashSet* s1, HashSet* s2) {
    if (!s1->count || !s2->count) return 0.0;
    int inter = hash_set_intersection_size(s1, s2);
    int uni = hash_set_union_size(s1, s2);
    return uni ? (double)inter / uni : 0.0;
}

double cosine_similarity(HashSet* s1, HashSet* s2) {
    if (!s1->count || !s2->count) return 0.0;
    int inter = hash_set_intersection_size(s1, s2);
    double mag = sqrt(s1->count * s2->count);
    return mag ? inter / mag : 0.0;
}

double containment_similarity(HashSet* s1, HashSet* s2) {
    if (!s1->count) return 0.0;
    int inter = hash_set_intersection_size(s1, s2);
    return (double)inter / s1->count;
}

double dice_coefficient(HashSet* s1, HashSet* s2) {
    if (!s1->count || !s2->count) return 0.0;
    int inter = hash_set_intersection_size(s1, s2);
    return (2.0 * inter) / (s1->count + s2->count);
}

void find_common_phrases(Document* target, Document* reference,
                         char phrases[5][MAX_TOKEN_LENGTH * 10], int* phrase_count) {
    *phrase_count = 0;
    TokenNode* tcur = target->tokens->head;
    while (tcur && *phrase_count < 5) {
        TokenNode* rcur = reference->tokens->head;
        while (rcur) {
            if (strcmp(tcur->token, rcur->token) == 0) {
                strcpy(phrases[*phrase_count], tcur->token);
                (*phrase_count)++;
                break;
            }
            rcur = rcur->next;
        }
        tcur = tcur->next;
    }
}

 double compute_similarity(const char* text1, const char* text2, int k) {
    Document* d1 = create_document("doc1");
    Document* d2 = create_document("doc2");
    preprocess_document(d1, text1);
    preprocess_document(d2, text2);
    generate_kgrams(d1, k);
    generate_kgrams(d2, k);

    double j = jaccard_similarity(d1->kgrams, d2->kgrams);
    double c = cosine_similarity(d1->kgrams, d2->kgrams);
    double ct = containment_similarity(d1->kgrams, d2->kgrams);
    double dsc = dice_coefficient(d1->kgrams, d2->kgrams);
    double avg = (j + c + ct + dsc) / 4.0;

    free_document(d1);
    free_document(d2);
    return avg;
}
